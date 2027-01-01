# SPDX-License-Identifier: AGPL-3.0-or-later
"""Guard test: every write action of the web UI has an API route with the same effect (#917).

Decision of 2026-12-16 ("API parity"): the UI stays server rendered, but everything it can change,
the apps and the MCP server must be able to change through ``/api/v1``. This test lists every
``POST`` route of the web UI (the UI only writes with ``POST``) and sorts it into one of three
tables:

* ``COVERED``: the API route that does the same (value: method and path of ``/api/v1``, without
  the prefix and ``/g/{slug}``, as in ``tests/test_mcp_api_coverage.py``). The test checks that the
  API route exists, whether it does the same is the decision of the inventory. The API changes
  a whole object with ``PATCH``/``PUT`` where the UI has one route per field or per step, so
  several web routes may point to the same API route.
* ``EXCEPTIONS``: no API route by decision, with the reason (session, factory reset, a step of a
  web wizard that the API does in one call).
* ``KNOWN_GAPS``: a real gap, grouped by area with the issue of the milestone "API-Parität" that
  closes it. The table only shrinks: the test fails for a stale entry, a new route never goes here
  but gets its API route in the same pull request.

Reading pages (``GET``) are a separate part of the milestone (#928).
"""

from fastapi import FastAPI

from tests.helpers import iter_routes
from tests.test_mcp_api_coverage import OPENAPI_PATHS, api_routes
from tutti.main import ALL_ROUTERS

API_PREFIX = "/api/v1/"

# Reasons for ``EXCEPTIONS``; each one is a decision, not a to-do
MCP_DOWN = "Writes nothing: answers 503 for the MCP server while its container is down (#1380)."
SESSION = "session of the browser (logout, demo login); the API has bearer tokens and no session"
FACTORY_RESET = "factory reset of the installation: a decision for a person at the screen (#921)"
ACCOUNT_DELETION = (
    "deleting an account for good removes all its data and cannot be undone: the admin types the "
    "name on the page (#356); the API sets the state `deletion`, the deletion stays on the page "
    "(decided on 19.12.2026)"
)
RETENTION = (
    "lifting the retention of the books is the step before deleting an account for good: the admin "
    "types the name on the page, like the deletion itself (#695)"
)
TEST_MAIL = "test mail of the server settings: a check by the app admin in the browser (#921)"
PREVIEW_STEP = (
    "intermediate step of a wizard (upload, check of the mapping, preview, candidates); the API "
    "does it in one call or in its own preview route"
)
LOOKUP_STEP = (
    "lookup of the scan page that only resolves a code; the API reads by number and lends in "
    "two calls"
)
PRINT = (
    "print sheet of data the API gives as JSON (`POST /register/people/{person_id}/access-link` "
    "answers the link and its expiry once); it changes nothing and is a POST only to keep the "
    "token out of the address (#960)"
)
CLAIM_STEP = (
    "confirmation in the browser at the end of the login: the person who opens the personal link "
    "says at the screen that the record is theirs (#960); a keeper links a login with "
    "`PUT /register/people/{person_id}/user`"
)

# Web route -> the API route that does the same. Several web routes may share one: the API changes
# a whole object (``PATCH``/``PUT``) where the UI has a route per field, per step or per entry.
COVERED: dict[str, str] = {
    "POST /accounts/{account_id}/exports": "POST /accounts/{account_id}/exports",
    "POST /accounts/{account_id}/modules/{key}/group": "PUT /accounts/{account_id}/modules/{key}/group",  # noqa: E501
    "POST /accounts/{account_id}/books": "POST /accounts/{account_id}/books",
    "POST /accounts/{account_id}/books/{books_id}": "PATCH /accounts/{account_id}/books/{books_id}",
    "POST /accounts/{account_id}/books/{books_id}/groups": "POST /accounts/{account_id}/books/{books_id}/groups",  # noqa: E501
    "POST /accounts/{account_id}/books/{books_id}/leading-group": "PUT /accounts/{account_id}/modules/{key}/group",  # noqa: E501
    "POST /accounts/{account_id}/books/{books_id}/delete": "DELETE /accounts/{account_id}/books/{books_id}",  # noqa: E501
    "POST /g/{slug}/admin/setlist-types/{setlist_type_id}/move": "PUT /setlist-types/{type_id}",
    "POST /g/{slug}/inventory/{type_path}/{item_id}/leave-set": "PATCH /inventory/items/{item_id}",
    "POST /g/{slug}/loans/{loan_id}/handover": "POST /loans/{loan_id}/handover",
    "POST /g/{slug}/setlists/{setlist_id}/share": "PUT /setlists/{setlist_id}/share",
    "POST /g/{slug}/setlists/{setlist_id}/share/revoke": "DELETE /setlists/{setlist_id}/share",
    "POST /g/{slug}/admin/export/allgemein": "POST /export/{module}",
    "POST /g/{slug}/admin/export/ausschuss": "POST /export/{module}",
    "POST /g/{slug}/admin/export/buchhaltung": "POST /export/{module}",
    "POST /g/{slug}/accounting/entries": "POST /accounting/entries",
    "POST /g/{slug}/accounting/entries/{accounting_entry_id}": "PATCH /accounting/entries/{accounting_entry_id}",  # noqa: E501
    "POST /g/{slug}/accounting/entries/{accounting_entry_id}/book": "POST /accounting/entries/{accounting_entry_id}/book",  # noqa: E501
    "POST /g/{slug}/accounting/entries/{accounting_entry_id}/reverse": "POST /accounting/entries/{accounting_entry_id}/reverse",  # noqa: E501
    "POST /g/{slug}/accounting/locking": "POST /accounting/locking",
    "POST /g/{slug}/accounting/locking/check": "POST /accounting/integrity",
    "POST /g/{slug}/accounting/locking/fiscal-years/{fiscal_year_id}/close": "POST /accounting/setup/fiscal-years/{fiscal_year_id}/close",  # noqa: E501
    "POST /g/{slug}/accounting/locking/fiscal-years/{fiscal_year_id}/delete": "POST /accounting/setup/fiscal-years/{fiscal_year_id}/delete-expired",  # noqa: E501
    "POST /g/{slug}/accounting/entries/{accounting_entry_id}/delete": "DELETE /accounting/entries/{accounting_entry_id}",  # noqa: E501
    "POST /g/{slug}/accounting/entries/{accounting_entry_id}/history": "POST /accounting/entries/{accounting_entry_id}/events",  # noqa: E501
    "POST /g/{slug}/accounting/documents": "POST /accounting/documents",
    "POST /g/{slug}/accounting/documents/{accounting_document_id}": "PATCH /accounting/documents/{accounting_document_id}",  # noqa: E501
    "POST /g/{slug}/accounting/documents/{accounting_document_id}/delete": "DELETE /accounting/documents/{accounting_document_id}",  # noqa: E501
    "POST /g/{slug}/accounting/documents/{accounting_document_id}/history": "POST /accounting/documents/{accounting_document_id}/events",  # noqa: E501
    "POST /g/{slug}/accounting/setup": "PATCH /accounting/setup/settings",
    "POST /g/{slug}/accounting/setup/expense-sheet": "PATCH /accounting/setup/settings",
    "POST /g/{slug}/register/joining-forms/{books_id}": "PATCH /register/joining-forms/{books_id}",
    "POST /g/{slug}/register/joining-forms/{books_id}/reset": "PATCH /register/joining-forms/{books_id}",  # noqa: E501
    "POST /g/{slug}/accounting/setup/vat-periods": "POST /accounting/setup/vat-periods",
    "POST /g/{slug}/accounting/setup/vat-periods/{vat_period_id}/delete": "DELETE /accounting/setup/vat-periods/{vat_period_id}",  # noqa: E501
    "POST /g/{slug}/accounting/setup/proposal-accounts": "PATCH /accounting/setup/proposal-accounts",  # noqa: E501
    "POST /g/{slug}/accounting/setup/ledger-accounts/load-chart": "POST /accounting/setup/ledger-accounts/load-chart",  # noqa: E501
    "POST /g/{slug}/accounting/setup/ledger-accounts": "POST /accounting/setup/ledger-accounts",
    "POST /g/{slug}/accounting/setup/ledger-accounts/{ledger_account_id}": "PATCH /accounting/setup/ledger-accounts/{ledger_account_id}",  # noqa: E501
    "POST /g/{slug}/accounting/setup/ledger-accounts/{ledger_account_id}/delete": "DELETE /accounting/setup/ledger-accounts/{ledger_account_id}",  # noqa: E501
    "POST /g/{slug}/accounting/setup/money-accounts": "POST /accounting/setup/money-accounts",
    "POST /g/{slug}/accounting/setup/money-accounts/{money_account_id}": "PATCH /accounting/setup/money-accounts/{money_account_id}",  # noqa: E501
    "POST /g/{slug}/accounting/setup/money-accounts/{money_account_id}/delete": "DELETE /accounting/setup/money-accounts/{money_account_id}",  # noqa: E501
    "POST /g/{slug}/accounting/setup/cost-centers": "POST /accounting/setup/cost-centers",
    "POST /g/{slug}/accounting/setup/cost-centers/{cost_center_id}": "PATCH /accounting/setup/cost-centers/{cost_center_id}",  # noqa: E501
    "POST /g/{slug}/accounting/setup/cost-centers/{cost_center_id}/delete": "DELETE /accounting/setup/cost-centers/{cost_center_id}",  # noqa: E501
    "POST /g/{slug}/accounting/setup/recurring-entries": "POST /accounting/setup/recurring-entries",
    "POST /g/{slug}/accounting/setup/recurring-entries/{recurring_entry_id}": "PATCH /accounting/setup/recurring-entries/{recurring_entry_id}",  # noqa: E501
    "POST /g/{slug}/accounting/setup/recurring-entries/{recurring_entry_id}/skip": "POST /accounting/setup/recurring-entries/{recurring_entry_id}/skip",  # noqa: E501
    "POST /g/{slug}/accounting/setup/recurring-entries/{recurring_entry_id}/delete": "DELETE /accounting/setup/recurring-entries/{recurring_entry_id}",  # noqa: E501
    "POST /g/{slug}/accounting/bank/transactions/{bank_transaction_id}/match": "POST /accounting/bank-transactions/{bank_transaction_id}/match",  # noqa: E501
    "POST /g/{slug}/accounting/bank/transactions/{bank_transaction_id}/release": "DELETE /accounting/bank-transactions/{bank_transaction_id}/match",  # noqa: E501
    "POST /g/{slug}/accounting/bank/imports": "POST /accounting/bank-imports",
    "POST /g/{slug}/accounting/bank/imports/{bank_import_id}/delete": "DELETE /accounting/bank-imports/{bank_import_id}",  # noqa: E501
    "POST /g/{slug}/accounting/bank/mapping": "PUT /accounting/setup/money-accounts/{money_account_id}/csv-mapping",  # noqa: E501
    "POST /g/{slug}/accounting/proposals/catch-up": "POST /accounting/proposals/catch-up",
    "POST /g/{slug}/accounting/proposals/{accounting_proposal_id}/reject": "POST /accounting/proposals/{accounting_proposal_id}/reject",  # noqa: E501
    "POST /g/{slug}/accounting/proposals/{accounting_proposal_id}/reopen": "POST /accounting/proposals/{accounting_proposal_id}/reopen",  # noqa: E501
    "POST /g/{slug}/accounting/proposals/{accounting_proposal_id}/confirm": "POST /accounting/proposals/{accounting_proposal_id}/confirm",  # noqa: E501
    "POST /g/{slug}/accounting/proposals/{accounting_proposal_id}/link": "POST /accounting/proposals/{accounting_proposal_id}/link",  # noqa: E501
    "POST /g/{slug}/accounting/my-expenses": "POST /accounting/my-expenses",
    "POST /g/{slug}/accounting/my-expenses/drafts": "POST /accounting/my-expenses/drafts",
    "POST /g/{slug}/accounting/my-expenses/drafts/{accounting_expense_draft_id}": "PATCH /accounting/my-expenses/drafts/{accounting_expense_draft_id}",  # noqa: E501
    "POST /g/{slug}/accounting/my-expenses/drafts/{accounting_expense_draft_id}/submit": "POST /accounting/my-expenses/drafts/{accounting_expense_draft_id}/submit",  # noqa: E501
    "POST /g/{slug}/accounting/my-expenses/drafts/{accounting_expense_draft_id}/delete": "DELETE /accounting/my-expenses/drafts/{accounting_expense_draft_id}",  # noqa: E501
    "POST /g/{slug}/accounting/my-expenses/payout-details/forget": "DELETE /accounting/my-expenses/payout-details",  # noqa: E501
    "POST /g/{slug}/accounting/my-expenses/{accounting_expense_claim_id}": "PATCH /accounting/my-expenses/{accounting_expense_claim_id}",  # noqa: E501
    "POST /g/{slug}/accounting/my-expenses/{accounting_expense_claim_id}/delete": "DELETE /accounting/my-expenses/{accounting_expense_claim_id}",  # noqa: E501
    "POST /g/{slug}/accounting/expenses": "POST /accounting/expenses",
    "POST /g/{slug}/accounting/expenses/{accounting_expense_claim_id}": "PATCH /accounting/expenses/{accounting_expense_claim_id}",  # noqa: E501
    "POST /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/ask": "POST /accounting/expenses/{accounting_expense_claim_id}/ask",  # noqa: E501
    "POST /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/approve": "POST /accounting/expenses/{accounting_expense_claim_id}/approve",  # noqa: E501
    "POST /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/approve-second": "POST /accounting/expenses/{accounting_expense_claim_id}/approve-second",  # noqa: E501
    "POST /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/take-back": "POST /accounting/expenses/{accounting_expense_claim_id}/take-back",  # noqa: E501
    "POST /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/reject": "POST /accounting/expenses/{accounting_expense_claim_id}/reject",  # noqa: E501
    "POST /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/pay": "POST /accounting/expenses/{accounting_expense_claim_id}/pay",  # noqa: E501
    "POST /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/take-out": "POST /accounting/expenses/{accounting_expense_claim_id}/take-out",  # noqa: E501
    "POST /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/history": "POST /accounting/expenses/{accounting_expense_claim_id}/events",  # noqa: E501
    "POST /g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/budget": "POST /accounting/setup/fiscal-years/{fiscal_year_id}/budget",  # noqa: E501
    "POST /g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/budget/take-over": "POST /accounting/setup/fiscal-years/{fiscal_year_id}/budget/take-over",  # noqa: E501
    "POST /g/{slug}/accounting/setup/budget-lines/{budget_line_id}": "PATCH /accounting/setup/budget-lines/{budget_line_id}",  # noqa: E501
    "POST /g/{slug}/accounting/setup/budget-lines/{budget_line_id}/delete": "DELETE /accounting/setup/budget-lines/{budget_line_id}",  # noqa: E501
    "POST /g/{slug}/accounting/setup/ledger-groups": "POST /accounting/setup/ledger-groups",
    "POST /g/{slug}/accounting/setup/ledger-groups/{ledger_group_id}": "PATCH /accounting/setup/ledger-groups/{ledger_group_id}",  # noqa: E501
    "POST /g/{slug}/accounting/setup/ledger-groups/{ledger_group_id}/delete": "DELETE /accounting/setup/ledger-groups/{ledger_group_id}",  # noqa: E501
    "POST /g/{slug}/accounting/audit": "POST /accounting/audits",
    "POST /g/{slug}/accounting/audit/{accounting_audit_id}/samples": "POST /accounting/audits/{accounting_audit_id}/samples",  # noqa: E501
    "POST /g/{slug}/accounting/audit/{accounting_audit_id}/entries/{accounting_entry_id}/mark": "POST /accounting/audits/{accounting_audit_id}/entries/{accounting_entry_id}/mark",  # noqa: E501
    "POST /g/{slug}/accounting/audit/{accounting_audit_id}/entries/{accounting_entry_id}/answer": "POST /accounting/audits/{accounting_audit_id}/entries/{accounting_entry_id}/answer",  # noqa: E501
    "POST /g/{slug}/accounting/audit/{accounting_audit_id}/close": "POST /accounting/audits/{accounting_audit_id}/close",  # noqa: E501
    "POST /g/{slug}/accounting/audit/{accounting_audit_id}/delete": "DELETE /accounting/audits/{accounting_audit_id}",  # noqa: E501
    "POST /g/{slug}/accounting/donations": "POST /accounting/donations",
    "POST /g/{slug}/accounting/donations/{accounting_donation_id}": "PATCH /accounting/donations/{accounting_donation_id}",  # noqa: E501
    "POST /g/{slug}/accounting/donations/{accounting_donation_id}/entry": "PUT /accounting/donations/{accounting_donation_id}/entry",  # noqa: E501
    "POST /g/{slug}/accounting/donations/{accounting_donation_id}/delete": "DELETE /accounting/donations/{accounting_donation_id}",  # noqa: E501
    "POST /g/{slug}/accounting/donations/{accounting_donation_id}/receipt": "POST /accounting/donations/{accounting_donation_id}/receipt",  # noqa: E501
    "POST /g/{slug}/accounting/donations/{accounting_donation_id}/history": "POST /accounting/donations/{accounting_donation_id}/events",  # noqa: E501
    "POST /g/{slug}/accounting/donation-receipts": "POST /accounting/donation-receipts",
    "POST /g/{slug}/accounting/donation-receipts/mail": "POST /accounting/donation-receipts/mail",
    "POST /g/{slug}/accounting/donation-receipts/{accounting_donation_receipt_id}/cancel": "POST /accounting/donation-receipts/{accounting_donation_receipt_id}/cancel",  # noqa: E501
    "POST /g/{slug}/accounting/donation-receipts/{accounting_donation_receipt_id}/mail": "POST /accounting/donation-receipts/{accounting_donation_receipt_id}/mail",  # noqa: E501
    "POST /g/{slug}/accounting/donors": "POST /accounting/donors",
    "POST /g/{slug}/accounting/donors/{accounting_donor_id}": "PATCH /accounting/donors/{accounting_donor_id}",  # noqa: E501
    "POST /g/{slug}/accounting/donors/{accounting_donor_id}/delete": "DELETE /accounting/donors/{accounting_donor_id}",  # noqa: E501
    "POST /g/{slug}/accounting/setup/donations": "PATCH /accounting/setup/donations",
    "POST /g/{slug}/accounting/setup/donations/signature": "PUT /accounting/setup/donations/signature",  # noqa: E501
    "POST /g/{slug}/accounting/setup/donations/signature/delete": "DELETE /accounting/setup/donations/signature",  # noqa: E501
    "POST /g/{slug}/accounting/expense-payments": "POST /accounting/expense-payments",
    "POST /g/{slug}/accounting/expense-payments/{accounting_expense_payment_id}/book": "POST /accounting/expense-payments/{accounting_expense_payment_id}/book",  # noqa: E501
    "POST /g/{slug}/accounting/expense-payments/{accounting_expense_payment_id}/cancel": "DELETE /accounting/expense-payments/{accounting_expense_payment_id}",  # noqa: E501
    "POST /g/{slug}/accounting/setup/bank-rules": "POST /accounting/setup/bank-rules",
    "POST /g/{slug}/accounting/setup/bank-rules/{bank_rule_id}": "PATCH /accounting/setup/bank-rules/{bank_rule_id}",  # noqa: E501
    "POST /g/{slug}/accounting/setup/bank-rules/{bank_rule_id}/delete": "DELETE /accounting/setup/bank-rules/{bank_rule_id}",  # noqa: E501
    "POST /g/{slug}/accounting/setup/fiscal-years": "POST /accounting/setup/fiscal-years",
    "POST /g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/delete": "DELETE /accounting/setup/fiscal-years/{fiscal_year_id}",  # noqa: E501
    "POST /g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/opening-balances": "PUT /accounting/setup/fiscal-years/{fiscal_year_id}/opening-balances",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/cost-center": "PUT /organisation/projects/{project_id}/cost-center",  # noqa: E501
    "POST /g/{slug}/admin/export/import": "POST /export/{module}",
    "POST /g/{slug}/admin/export/inventar": "POST /export/{module}",
    "POST /g/{slug}/admin/export/mitglieder": "POST /export/{module}",
    "POST /g/{slug}/admin/export/noten": "POST /export/{module}",
    "POST /g/{slug}/admin/export/organisation": "POST /export/{module}",
    "POST /g/{slug}/committee/meetings/{meeting_id}/history": "POST /committee/meetings/{meeting_id}/events",  # noqa: E501
    "POST /g/{slug}/committee/offices/{office_id}/history": "POST /committee/offices/{office_id}/events",  # noqa: E501
    "POST /g/{slug}/committee/rubrics/{rubric_id}/history": "POST /committee/rubrics/{rubric_id}/events",  # noqa: E501
    "POST /g/{slug}/committee/seats/{seat_id}/history": "POST /committee/seats/{seat_id}/events",  # noqa: E501
    "POST /g/{slug}/committee/templates/{committee_template_id}/history": "POST /committee/templates/{committee_template_id}/events",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/history": "POST /organisation/projects/{project_id}/events",  # noqa: E501
    "POST /g/{slug}/organisation/tasks/{task_id}/history": "POST /organisation/tasks/{task_id}/events",  # noqa: E501
    "POST /g/{slug}/setlists/{setlist_id}/history": "POST /setlists/{setlist_id}/events",  # noqa: E501
    "POST /color-mode": "PATCH /me",
    "POST /language": "PATCH /me",
    "POST /me/accent": "PATCH /me",
    "POST /g/{slug}/folder/{setlist_id}/recordings": "PUT /folder/recordings",
    "POST /g/{slug}/profile/columns": "PUT /profile/columns",
    "POST /g/{slug}/profile/instruments": "POST /profile/instruments",
    "POST /g/{slug}/profile/instruments/{member_instrument_id}/delete": (
        "DELETE /profile/instruments/{member_instrument_id}"
    ),
    "POST /g/{slug}/profile/start-group": "PUT /profile/start-group",
    "POST /admin/accounts": "POST /admin/accounts",
    "POST /admin/accounts/import": "POST /admin/accounts/import",
    "POST /admin/accounts/{account_id}/groups": "POST /admin/accounts/{account_id}/groups",
    "POST /admin/accounts/{account_id}/owners": "POST /admin/accounts/{account_id}/owners",
    "POST /admin/accounts/{account_id}/owners/{user_id}/remove": "DELETE /admin/accounts/{account_id}/owners/{user_id}",  # noqa: E501
    "POST /admin/accounts/{account_id}/quota": "PUT /admin/accounts/{account_id}/quota",
    "POST /admin/accounts/{account_id}/rename": "PATCH /admin/accounts/{account_id}",
    "POST /admin/accounts/{account_id}/state": "PATCH /admin/accounts/{account_id}",
    "POST /admin/catalog": "POST /admin/catalog",
    "POST /admin/catalog/{piece_id}": "PUT /admin/catalog/{piece_id}",
    "POST /admin/catalog/{piece_id}/delete": "DELETE /admin/catalog/{piece_id}",
    "POST /admin/groups": "POST /admin/groups",
    "POST /admin/quotas": "POST /admin/quota-profiles",
    "POST /admin/quotas/{profile_id}": "PUT /admin/quota-profiles/{profile_id}",
    "POST /admin/quotas/{profile_id}/delete": "DELETE /admin/quota-profiles/{profile_id}",
    "POST /admin/instruments": "POST /admin/instruments",
    "POST /admin/instruments/order": "PUT /admin/instruments/order",
    "POST /admin/instruments/{instrument_id}/delete": "DELETE /admin/instruments/{instrument_id}",
    "POST /admin/instruments/{instrument_id}/edit": "PATCH /admin/instruments/{instrument_id}",
    "POST /admin/instruments/{instrument_id}/move": "POST /admin/instruments/{instrument_id}/move",
    "POST /admin/instruments/{instrument_id}/rename": "PATCH /admin/instruments/{instrument_id}",
    "POST /admin/instruments/{instrument_id}/synonyms": "POST /admin/instruments/{instrument_id}/synonyms",  # noqa: E501
    "POST /admin/instruments/{instrument_id}/synonyms/{synonym_id}/delete": "DELETE /admin/instruments/{instrument_id}/synonyms/{synonym_id}",  # noqa: E501
    "POST /g/{slug}/admin/imports": "POST /imports",
    "POST /g/{slug}/admin/imports/{job_id}/confirm": "POST /imports/{job_id}/confirm",
    "POST /g/{slug}/admin/imports/{job_id}/delete": "DELETE /imports/{job_id}",
    "POST /g/{slug}/admin/instruments": "POST /instruments",
    "POST /g/{slug}/admin/instruments/order": "PUT /instruments/order",
    "POST /g/{slug}/admin/instruments/{instrument_id}/edit": "PATCH /instruments/{instrument_id}",
    "POST /g/{slug}/admin/instruments/{instrument_id}/move": "POST /instruments/{instrument_id}/move",  # noqa: E501
    "POST /g/{slug}/admin/instruments/{instrument_id}/synonyms": "POST /instruments/{instrument_id}/synonyms",  # noqa: E501
    "POST /g/{slug}/admin/instruments/{instrument_id}/synonyms/{synonym_id}/delete": "DELETE /instruments/{instrument_id}/synonyms/{synonym_id}",  # noqa: E501
    "POST /g/{slug}/admin/loan-terms": "PUT /loan-terms/{scope}",
    "POST /g/{slug}/admin/loan-terms/signatures": "PUT /slip-settings",
    "POST /g/{slug}/admin/members/{membership_id}/roles": "PUT /members/{membership_id}/roles",
    "POST /g/{slug}/admin/members": "POST /members",
    "POST /g/{slug}/admin/members/{membership_id}/remove": "DELETE /members/{membership_id}",
    "POST /g/{slug}/admin/roles/{role_id}/members": "PUT /roles/{role_id}/members/{membership_id}",
    "POST /g/{slug}/admin/roles/{role_id}/members/{membership_id}/delete": "DELETE /roles/{role_id}/members/{membership_id}",  # noqa: E501
    "POST /g/{slug}/leave": "POST /leave",
    "POST /g/{slug}/admin/roles": "POST /roles",
    "POST /g/{slug}/admin/roles/{role_id}": "PUT /roles/{role_id}",
    "POST /g/{slug}/admin/roles/{role_id}/delete": "DELETE /roles/{role_id}",
    "POST /g/{slug}/admin/setlist-templates/{setlist_template_id}": "PUT /setlist-templates/{setlist_template_id}",  # noqa: E501
    "POST /g/{slug}/admin/setlist-templates/{setlist_template_id}/delete": "DELETE /setlist-templates/{setlist_template_id}",  # noqa: E501
    "POST /g/{slug}/admin/setlist-types": "POST /setlist-types",
    "POST /g/{slug}/admin/setlist-types/{setlist_type_id}": "PUT /setlist-types/{type_id}",
    "POST /g/{slug}/admin/setlist-types/{setlist_type_id}/delete": "DELETE /setlist-types/{type_id}",  # noqa: E501
    "POST /g/{slug}/admin/settings": "PUT /settings",
    "POST /g/{slug}/admin/settings/heading-font": "PUT /settings/heading-font",
    "POST /g/{slug}/admin/settings/heading-font/delete": "DELETE /settings/heading-font",
    "POST /g/{slug}/admin/settings/logo": "PUT /settings/logo",
    "POST /g/{slug}/admin/settings/logo/delete": "DELETE /settings/logo",
    "POST /g/{slug}/admin/settings/modules": "PUT /settings/modules",
    "POST /g/{slug}/admin/settings/slug": "PUT /settings/slug",
    "POST /g/{slug}/admin/settings/modules/order/move": "PUT /modules/order",
    "POST /g/{slug}/admin/settings/modules/order/reset": "DELETE /modules/order",
    "POST /g/{slug}/admin/shops": "PUT /shops",
    "POST /g/{slug}/admin/stock-import/confirm": "POST /stock-import",
    "POST /g/{slug}/profile/calendar/delete": "DELETE /me/calendar",
    "POST /g/{slug}/profile/calendar/kinds": "PUT /me/calendar/kinds",
    "POST /g/{slug}/profile/calendar/link": "POST /me/calendar",
    # The shared address book (#1435)
    "POST /g/{slug}/addresses": "POST /addresses",
    "POST /g/{slug}/addresses/{address_id}": "PATCH /addresses/{address_id}",
    "POST /g/{slug}/addresses/{address_id}/delete": "DELETE /addresses/{address_id}",
    # Letters of the committee (#1433); the recipients are one list of the letter in the API
    "POST /g/{slug}/committee/letter-templates": "POST /committee/letter-templates",
    "POST /g/{slug}/committee/letter-templates/settings": "PUT /committee/letter-settings",
    "POST /g/{slug}/committee/letter-templates/{letter_template_id}": "PATCH /committee/letter-templates/{letter_template_id}",  # noqa: E501
    "POST /g/{slug}/committee/letter-templates/{letter_template_id}/delete": "DELETE /committee/letter-templates/{letter_template_id}",  # noqa: E501
    "POST /g/{slug}/committee/letters": "POST /committee/letters",
    "POST /g/{slug}/committee/letters/{letter_id}/copy": "POST /committee/letters/{letter_id}/copy",
    "POST /g/{slug}/committee/letters/{letter_id}/delete": "DELETE /committee/letters/{letter_id}",
    "POST /g/{slug}/committee/letters/{letter_id}/edit": "PATCH /committee/letters/{letter_id}",
    "POST /g/{slug}/committee/letters/{letter_id}/history": "POST /committee/letters/{letter_id}/events",  # noqa: E501
    "POST /g/{slug}/committee/letters/{letter_id}/mark-sent": "POST /committee/letters/{letter_id}/mark-sent",  # noqa: E501
    "POST /g/{slug}/committee/letters/{letter_id}/recipients": "PATCH /committee/letters/{letter_id}",  # noqa: E501
    "POST /g/{slug}/committee/letters/{letter_id}/recipients/from-book": "PATCH /committee/letters/{letter_id}",  # noqa: E501
    "POST /g/{slug}/committee/letters/{letter_id}/recipients/{recipient_id}": "PATCH /committee/letters/{letter_id}",  # noqa: E501
    "POST /g/{slug}/committee/letters/{letter_id}/recipients/{recipient_id}/delete": "PATCH /committee/letters/{letter_id}",  # noqa: E501
    "POST /g/{slug}/committee/appointments": "POST /committee/appointments",
    "POST /g/{slug}/committee/appointments/{appointment_id}": "PATCH /committee/appointments/{appointment_id}",  # noqa: E501
    "POST /g/{slug}/committee/appointments/{appointment_id}/delete": "DELETE /committee/appointments/{appointment_id}",  # noqa: E501
    "POST /g/{slug}/committee/appointments/{appointment_id}/status": "PATCH /committee/appointments/{appointment_id}",  # noqa: E501
    "POST /g/{slug}/committee/assembly-template": "POST /committee/templates/general-assembly-default",  # noqa: E501
    "POST /g/{slug}/committee/birthdays": "POST /committee/birthdays",
    "POST /g/{slug}/committee/birthdays/from-register": "POST /committee/birthdays/from-register",
    "POST /g/{slug}/committee/birthdays/{birthday_id}": "PATCH /committee/birthdays/{birthday_id}",
    "POST /g/{slug}/committee/birthdays/{birthday_id}/delete": "DELETE /committee/birthdays/{birthday_id}",  # noqa: E501
    "POST /g/{slug}/committee/birthdays/{birthday_id}/done": "PATCH /committee/birthdays/{birthday_id}",  # noqa: E501
    "POST /g/{slug}/committee/bylaws": "POST /committee/bylaws",
    "POST /g/{slug}/committee/bylaws/{committee_bylaw_id}": "PATCH /committee/bylaws/{bylaw_id}",
    "POST /g/{slug}/committee/bylaws/{committee_bylaw_id}/delete": "DELETE /committee/bylaws/{bylaw_id}",  # noqa: E501
    "POST /g/{slug}/committee/bylaws/{committee_bylaw_id}/versions": "POST /committee/bylaws/{bylaw_id}/versions",  # noqa: E501
    "POST /g/{slug}/committee/bylaws/{committee_bylaw_id}/versions/{committee_bylaw_version_id}/adopt": "POST /committee/bylaws/{bylaw_id}/versions/{version_id}/status",  # noqa: E501
    "POST /g/{slug}/committee/bylaws/{committee_bylaw_id}/versions/{committee_bylaw_version_id}/delete": "DELETE /committee/bylaws/{bylaw_id}/versions/{version_id}",  # noqa: E501
    "POST /g/{slug}/committee/bylaws/{committee_bylaw_id}/versions/{committee_bylaw_version_id}/force": "POST /committee/bylaws/{bylaw_id}/versions/{version_id}/status",  # noqa: E501
    "POST /g/{slug}/committee/bylaws/{committee_bylaw_id}/versions/{committee_bylaw_version_id}/label": "PATCH /committee/bylaws/{bylaw_id}/versions/{version_id}",  # noqa: E501
    "POST /g/{slug}/committee/bylaws/{committee_bylaw_id}/versions/{committee_bylaw_version_id}/paste": "PATCH /committee/bylaws/{bylaw_id}/versions/{version_id}",  # noqa: E501
    "POST /g/{slug}/committee/bylaws/{committee_bylaw_id}/versions/{committee_bylaw_version_id}/paste/preview": "POST /committee/bylaws/{bylaw_id}/versions/{version_id}/parse",  # noqa: E501
    "POST /g/{slug}/committee/bylaws/{committee_bylaw_id}/versions/{committee_bylaw_version_id}/sections": "PATCH /committee/bylaws/{bylaw_id}/versions/{version_id}",  # noqa: E501
    "POST /g/{slug}/committee/bylaws/{committee_bylaw_id}/versions/{committee_bylaw_version_id}/sections/{pos}": "PATCH /committee/bylaws/{bylaw_id}/versions/{version_id}",  # noqa: E501
    "POST /g/{slug}/committee/bylaws/{committee_bylaw_id}/versions/{committee_bylaw_version_id}/sections/{pos}/delete": "PATCH /committee/bylaws/{bylaw_id}/versions/{version_id}",  # noqa: E501
    "POST /g/{slug}/committee/bylaws/{committee_bylaw_id}/versions/{committee_bylaw_version_id}/sections/{pos}/move": "PATCH /committee/bylaws/{bylaw_id}/versions/{version_id}",  # noqa: E501
    "POST /g/{slug}/committee/bylaws/{committee_bylaw_id}/versions/{committee_bylaw_version_id}/sections/{pos}/paragraphs": "PATCH /committee/bylaws/{bylaw_id}/versions/{version_id}",  # noqa: E501
    "POST /g/{slug}/committee/bylaws/{committee_bylaw_id}/versions/{committee_bylaw_version_id}/sections/{pos}/paragraphs/{index}": "PATCH /committee/bylaws/{bylaw_id}/versions/{version_id}",  # noqa: E501
    "POST /g/{slug}/committee/bylaws/{committee_bylaw_id}/versions/{committee_bylaw_version_id}/sections/{pos}/paragraphs/{index}/delete": "PATCH /committee/bylaws/{bylaw_id}/versions/{version_id}",  # noqa: E501
    "POST /g/{slug}/committee/bylaws/{committee_bylaw_id}/versions/{committee_bylaw_version_id}/sections/{pos}/paragraphs/{index}/move": "PATCH /committee/bylaws/{bylaw_id}/versions/{version_id}",  # noqa: E501
    "POST /g/{slug}/committee/decisions/{decision_id}": "PATCH /committee/decisions/{decision_id}",
    "POST /g/{slug}/committee/decisions/{decision_id}/adopt-bylaw": "POST /committee/decisions/{decision_id}/adopt-bylaw",  # noqa: E501
    "POST /g/{slug}/committee/decisions/{decision_id}/delete": "DELETE /committee/decisions/{decision_id}",  # noqa: E501
    "POST /g/{slug}/committee/decisions/{decision_id}/projects": "POST /committee/decisions/{decision_id}/links",  # noqa: E501
    "POST /g/{slug}/committee/decisions/{decision_id}/projects/{committee_decision_link_id}/delete": "DELETE /committee/decisions/{decision_id}/links/{committee_decision_link_id}",  # noqa: E501
    "POST /g/{slug}/committee/documents/{committee_document_id}/delete": "DELETE /committee/documents/{committee_document_id}",  # noqa: E501
    "POST /g/{slug}/committee/meetings": "POST /committee/meetings",
    "POST /g/{slug}/committee/meetings/import": "POST /committee/meetings/import",
    "POST /g/{slug}/committee/meetings/{meeting_id}/appointments/{appointment_id}/task": "POST /committee/tasks",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/assembly/elections": "POST /committee/meetings/{meeting_id}/elections/prepare",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/assembly/elections/new": "POST /committee/meetings/{meeting_id}/elections",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/assembly/elections/{election_id}": "PATCH /committee/meetings/{meeting_id}/elections/{election_id}",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/assembly/elections/{election_id}/adopt": "POST /committee/meetings/{meeting_id}/elections/{election_id}/adopt",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/assembly/elections/{election_id}/delete": "DELETE /committee/meetings/{meeting_id}/elections/{election_id}",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/assembly/heads": "PATCH /committee/meetings/{meeting_id}",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/assembly/publish": "PATCH /committee/meetings/{meeting_id}",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/attendance": "PUT /committee/meetings/{meeting_id}/attendance/me",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/cancel": "POST /committee/meetings/{meeting_id}/cancel",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/carry-over": "POST /committee/meetings/{meeting_id}/carry-over",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/chair": "PATCH /committee/meetings/{meeting_id}",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/decisions": "POST /committee/items/{committee_item_id}/decisions",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/delete": "DELETE /committee/meetings/{meeting_id}",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/documents": "POST /committee/meetings/{meeting_id}/documents",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/import-close": "POST /committee/meetings/{meeting_id}/import-close",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/items": "POST /committee/meetings/{meeting_id}/items",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/items/{committee_item_id}": "PATCH /committee/items/{committee_item_id}",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/items/{committee_item_id}/delete": "DELETE /committee/items/{committee_item_id}",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/items/{committee_item_id}/move": "PUT /committee/meetings/{meeting_id}/order",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/items/{committee_item_id}/projects": "POST /committee/items/{committee_item_id}/links",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/items/{committee_item_id}/projects/{committee_item_link_id}/adopt": "POST /committee/items/{committee_item_id}/links/{committee_item_link_id}/status/adopt",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/items/{committee_item_id}/projects/{committee_item_link_id}/delete": "DELETE /committee/items/{committee_item_id}/links/{committee_item_link_id}",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/minutes/attendance": "PUT /committee/meetings/{meeting_id}/attendances",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/minutes/header": "PATCH /committee/meetings/{meeting_id}",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/minutes/items/{committee_item_id}": "PATCH /committee/items/{committee_item_id}",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/minutes/status": "POST /committee/meetings/{meeting_id}/status",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/reinstate": "POST /committee/meetings/{meeting_id}/reinstate",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/rules": "PATCH /committee/meetings/{meeting_id}",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/rules/template": "PATCH /committee/meetings/{meeting_id}",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/sections": "POST /committee/meetings/{meeting_id}/sections",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/sections/delete": "DELETE /committee/meetings/{meeting_id}/sections/{section_id}",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/reschedule": "PATCH /committee/meetings/{meeting_id}",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/save-as-template": "POST /committee/meetings/{meeting_id}/save-as-template",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/send": "POST /committee/meetings/{meeting_id}/send",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/sign": "POST /committee/meetings/{meeting_id}/signatures",  # noqa: E501
    "POST /g/{slug}/committee/meetings/{meeting_id}/tasks": "POST /committee/tasks",
    "POST /g/{slug}/committee/meetings/{meeting_id}/topics": "POST /committee/meetings/{meeting_id}/topics",  # noqa: E501
    "POST /g/{slug}/committee/mine/{committee_task_id}": "PATCH /committee/mine/tasks/{committee_task_id}",  # noqa: E501
    "POST /g/{slug}/committee/office-settings": "PUT /committee/office-settings",
    "POST /g/{slug}/committee/offices": "POST /committee/offices",
    "POST /g/{slug}/committee/offices/defaults": "POST /committee/offices/defaults",
    "POST /g/{slug}/committee/offices/{office_id}": "PATCH /committee/offices/{office_id}",
    "POST /g/{slug}/committee/offices/{office_id}/delete": "DELETE /committee/offices/{office_id}",
    "POST /g/{slug}/committee/offices/{office_id}/move": "PUT /committee/offices/order",
    "POST /g/{slug}/committee/reminder-settings": "PUT /committee/reminder-settings",
    "POST /g/{slug}/committee/rubrics": "POST /committee/rubrics",
    "POST /g/{slug}/committee/rubrics/defaults": "POST /committee/rubrics/defaults",
    "POST /g/{slug}/committee/rubrics/{rubric_id}/archive": "PATCH /committee/rubrics/{rubric_id}",
    "POST /g/{slug}/committee/rubrics/{rubric_id}/delete": "DELETE /committee/rubrics/{rubric_id}",
    "POST /g/{slug}/committee/rubrics/{rubric_id}/move": "PUT /committee/rubrics/order",
    "POST /g/{slug}/committee/rubrics/{rubric_id}/rename": "PATCH /committee/rubrics/{rubric_id}",
    "POST /g/{slug}/committee/rubrics/{rubric_id}/responsibles": "PATCH /committee/rubrics/{rubric_id}",  # noqa: E501
    "POST /g/{slug}/committee/seats": "POST /committee/seats",
    "POST /g/{slug}/committee/seats/{seat_id}": "PATCH /committee/seats/{seat_id}",
    "POST /g/{slug}/committee/seats/{seat_id}/delete": "DELETE /committee/seats/{seat_id}",
    "POST /g/{slug}/committee/seats/{seat_id}/end": "PATCH /committee/seats/{seat_id}",
    "POST /g/{slug}/committee/seats/{seat_id}/move": "PUT /committee/seats/order",
    "POST /g/{slug}/committee/signing-settings": "PUT /committee/signing-settings",
    "POST /g/{slug}/committee/tasks/{committee_task_id}": "PATCH /committee/tasks/{committee_task_id}",  # noqa: E501
    "POST /g/{slug}/committee/tasks/{committee_task_id}/delete": "DELETE /committee/tasks/{committee_task_id}",  # noqa: E501
    "POST /g/{slug}/committee/tasks/{committee_task_id}/handover": "POST /committee/tasks/{committee_task_id}/handover",  # noqa: E501
    "POST /g/{slug}/committee/tasks/{committee_task_id}/status": "PATCH /committee/tasks/{committee_task_id}",  # noqa: E501
    "POST /g/{slug}/committee/templates": "POST /committee/templates",
    "POST /g/{slug}/committee/templates/{committee_template_id}": "PATCH /committee/templates/{committee_template_id}",  # noqa: E501
    "POST /g/{slug}/committee/templates/{committee_template_id}/assembly": "PATCH /committee/templates/{committee_template_id}",  # noqa: E501
    "POST /g/{slug}/committee/templates/{committee_template_id}/copy": "POST /committee/templates/{committee_template_id}/copy",  # noqa: E501
    "POST /g/{slug}/committee/templates/{committee_template_id}/default": "PATCH /committee/templates/{committee_template_id}",  # noqa: E501
    "POST /g/{slug}/committee/templates/{committee_template_id}/delete": "DELETE /committee/templates/{committee_template_id}",  # noqa: E501
    "POST /g/{slug}/committee/templates/{committee_template_id}/rules": "PATCH /committee/templates/{committee_template_id}",  # noqa: E501
    "POST /g/{slug}/committee/templates/{committee_template_id}/sections": "PATCH /committee/templates/{committee_template_id}",  # noqa: E501
    "POST /g/{slug}/committee/templates/{committee_template_id}/sections/{rubric_id}": "PATCH /committee/templates/{committee_template_id}",  # noqa: E501
    "POST /g/{slug}/committee/templates/{committee_template_id}/sections/{rubric_id}/delete": "PATCH /committee/templates/{committee_template_id}",  # noqa: E501
    "POST /g/{slug}/committee/templates/{committee_template_id}/sections/{rubric_id}/move": "PATCH /committee/templates/{committee_template_id}",  # noqa: E501
    "POST /g/{slug}/committee/topics": "POST /committee/topics",
    "POST /g/{slug}/committee/topics/take": "POST /committee/meetings/{meeting_id}/topics",
    "POST /g/{slug}/committee/topics/{topic_id}": "PATCH /committee/topics/{topic_id}",
    "POST /g/{slug}/committee/topics/{topic_id}/delete": "DELETE /committee/topics/{topic_id}",
    "POST /g/{slug}/committee/topics/{topic_id}/responsibles": "PATCH /committee/topics/{topic_id}",
    "POST /g/{slug}/committee/topics/{topic_id}/status": "PATCH /committee/topics/{topic_id}",
    "POST /g/{slug}/inventory/categories": "POST /inventory/categories",
    "POST /g/{slug}/inventory/categories/{category_id}": "PATCH /inventory/categories/{category_id}",  # noqa: E501
    "POST /g/{slug}/inventory/categories/{category_id}/delete": "DELETE /inventory/categories/{category_id}",  # noqa: E501
    "POST /g/{slug}/inventory/counts": "POST /inventory/counts",
    "POST /g/{slug}/inventory/counts/{count_id}/delete": "DELETE /inventory/counts/{count_id}",
    "POST /g/{slug}/inventory/counts/{count_id}/entries/{count_entry_id}": "PATCH /inventory/counts/{count_id}/entries/{count_entry_id}",  # noqa: E501
    "POST /g/{slug}/inventory/counts/{count_id}/finish": "POST /inventory/counts/{count_id}/finish",
    "POST /g/{slug}/inventory/counts/{count_id}/retire": "POST /inventory/counts/{count_id}/retire",
    "POST /g/{slug}/inventory/counts/{count_id}/scan": "POST /inventory/counts/{count_id}/scan",
    "POST /g/{slug}/inventory/import": "POST /inventory/import/analyze",
    "POST /g/{slug}/inventory/import/confirm": "POST /inventory/import/apply",
    "POST /g/{slug}/inventory/locations": "PUT /inventory/value-lists/{kind}",
    "POST /g/{slug}/inventory/makers": "PUT /inventory/value-lists/{kind}",
    "POST /g/{slug}/inventory/makers/models": "PUT /inventory/value-lists/{kind}",
    "POST /g/{slug}/inventory/mine/confirm": "POST /inventory/mine/confirm",
    "POST /g/{slug}/inventory/mine/{item_id}/report": "POST /inventory/mine/{item_id}/reports",
    "POST /g/{slug}/inventory/shares": "PUT /inventory/shares",
    "POST /g/{slug}/inventory/shares/{share_id}/delete": "DELETE /inventory/shares/{share_id}",
    "POST /g/{slug}/inventory/{type_path}": "POST /inventory/items",
    "POST /g/{slug}/inventory/{type_path}/{item_id}/attachments": "POST /inventory/items/{item_id}/attachments",  # noqa: E501
    "POST /g/{slug}/inventory/{type_path}/{item_id}/attachments/{attachment_id}": "PATCH /inventory/items/{item_id}/attachments/{attachment_id}",  # noqa: E501
    "POST /g/{slug}/inventory/{type_path}/{item_id}/attachments/{attachment_id}/cover": "PATCH /inventory/items/{item_id}/attachments/{attachment_id}",  # noqa: E501
    "POST /g/{slug}/inventory/{type_path}/{item_id}/attachments/{attachment_id}/delete": "DELETE /inventory/items/{item_id}/attachments/{attachment_id}",  # noqa: E501
    "POST /g/{slug}/inventory/{type_path}/{item_id}/attachments/{attachment_id}/receipt": "PATCH /inventory/items/{item_id}/attachments/{attachment_id}",  # noqa: E501
    "POST /g/{slug}/inventory/{type_path}/{item_id}/delete": "DELETE /inventory/items/{item_id}",
    "POST /g/{slug}/inventory/{type_path}/{item_id}/edit": "PATCH /inventory/items/{item_id}",
    "POST /g/{slug}/inventory/{type_path}/{item_id}/maintenance": "POST /inventory/items/{item_id}/maintenance",  # noqa: E501
    "POST /g/{slug}/inventory/{type_path}/{item_id}/maintenance/{maintenance_id}": "PATCH /inventory/maintenance/{maintenance_id}",  # noqa: E501
    "POST /g/{slug}/inventory/{type_path}/{item_id}/maintenance/{maintenance_id}/delete": "DELETE /inventory/maintenance/{maintenance_id}",  # noqa: E501
    "POST /g/{slug}/inventory/{type_path}/{item_id}/parts": "POST /inventory/items/{item_id}/parts",
    "POST /g/{slug}/inventory/{type_path}/{item_id}/reservations/{reservation_id}/cancel": "DELETE /inventory/items/{item_id}/reservations/{reservation_id}",  # noqa: E501
    "POST /g/{slug}/inventory/{type_path}/{item_id}/restore": "POST /inventory/items/{item_id}/restore",  # noqa: E501
    "POST /g/{slug}/inventory/{type_path}/{item_id}/retire": "POST /inventory/items/{item_id}/retire",  # noqa: E501
    "POST /g/{slug}/loans": "POST /loans",
    "POST /g/{slug}/loans/batch": "POST /loans/batch",
    "POST /g/{slug}/loans/{loan_id}/extend": "POST /loans/{loan_id}/extend",
    "POST /g/{slug}/loans/{loan_id}/return": "POST /loans/{loan_id}/return",
    "POST /g/{slug}/loans/{loan_id}/write-off": "POST /loans/{loan_id}/write-off",
    "POST /g/{slug}/organisation/bring-categories/{bring_category_id}": "PATCH /organisation/bring-categories/{bring_category_id}",  # noqa: E501
    "POST /g/{slug}/organisation/bring-categories/{bring_category_id}/delete": "DELETE /organisation/bring-categories/{bring_category_id}",  # noqa: E501
    "POST /g/{slug}/organisation/bring-categories/{bring_category_id}/pledges": "POST /organisation/bring-categories/{bring_category_id}/pledges",  # noqa: E501
    "POST /g/{slug}/organisation/bring-pledges/{bring_pledge_id}": "PATCH /organisation/bring-pledges/{bring_pledge_id}",  # noqa: E501
    "POST /g/{slug}/organisation/bring-pledges/{bring_pledge_id}/delete": "DELETE /organisation/bring-pledges/{bring_pledge_id}",  # noqa: E501
    "POST /g/{slug}/organisation/checklist-items/{checklist_item_id}": "PATCH /organisation/checklist-items/{checklist_item_id}",  # noqa: E501
    "POST /g/{slug}/organisation/checklist-items/{checklist_item_id}/check": "POST /organisation/checklist-items/{checklist_item_id}/check",  # noqa: E501
    "POST /g/{slug}/organisation/checklist-items/{checklist_item_id}/delete": "DELETE /organisation/checklist-items/{checklist_item_id}",  # noqa: E501
    "POST /g/{slug}/organisation/checklist-items/{checklist_item_id}/move": "PATCH /organisation/checklist-items/{checklist_item_id}",  # noqa: E501
    "POST /g/{slug}/organisation/checklists/{checklist_id}": "PATCH /organisation/checklists/{checklist_id}",  # noqa: E501
    "POST /g/{slug}/organisation/checklists/{checklist_id}/delete": "DELETE /organisation/checklists/{checklist_id}",  # noqa: E501
    "POST /g/{slug}/organisation/checklists/{checklist_id}/items": "POST /organisation/checklists/{checklist_id}/items",  # noqa: E501
    "POST /g/{slug}/organisation/checklists/{checklist_id}/move": "PATCH /organisation/checklists/{checklist_id}",  # noqa: E501
    "POST /g/{slug}/organisation/checklists/{checklist_id}/reset": "POST /organisation/checklists/{checklist_id}/reset",  # noqa: E501
    "POST /g/{slug}/organisation/contact-links/{contact_link_id}": "PATCH /organisation/contact-links/{contact_link_id}",  # noqa: E501
    "POST /g/{slug}/organisation/contact-links/{contact_link_id}/delete": "DELETE /organisation/contact-links/{contact_link_id}",  # noqa: E501
    "POST /g/{slug}/organisation/contacts": "POST /organisation/contacts",
    "POST /g/{slug}/organisation/contacts/{contact_id}": "PATCH /organisation/contacts/{contact_id}",  # noqa: E501
    "POST /g/{slug}/organisation/contacts/{contact_id}/delete": "DELETE /organisation/contacts/{contact_id}",  # noqa: E501
    "POST /g/{slug}/organisation/documents/{document_id}": "PATCH /organisation/documents/{document_id}",  # noqa: E501
    "POST /g/{slug}/organisation/documents/{document_id}/delete": "DELETE /organisation/documents/{document_id}",  # noqa: E501
    "POST /g/{slug}/organisation/cash-registers/{cash_register_id}": "PUT /organisation/cash-registers/{cash_register_id}",  # noqa: E501
    "POST /g/{slug}/organisation/cash-registers/{cash_register_id}/confirm": "POST /organisation/cash-registers/{cash_register_id}/confirm",  # noqa: E501
    "POST /g/{slug}/organisation/cash-registers/{cash_register_id}/counts": "POST /organisation/cash-registers/{cash_register_id}/counts",  # noqa: E501
    "POST /g/{slug}/organisation/cash-registers/{cash_register_id}/counts/{cash_count_id}": "PUT /organisation/cash-registers/{cash_register_id}/counts/{cash_count_id}",  # noqa: E501
    "POST /g/{slug}/organisation/cash-registers/{cash_register_id}/counts/{cash_count_id}/delete": "DELETE /organisation/cash-registers/{cash_register_id}/counts/{cash_count_id}",  # noqa: E501
    "POST /g/{slug}/organisation/cash-registers/{cash_register_id}/delete": "DELETE /organisation/cash-registers/{cash_register_id}",  # noqa: E501
    "POST /g/{slug}/organisation/cash-registers/{cash_register_id}/expenses": "POST /organisation/cash-registers/{cash_register_id}/expenses",  # noqa: E501
    "POST /g/{slug}/organisation/cash-registers/{cash_register_id}/expenses/{cash_expense_id}": "PUT /organisation/cash-registers/{cash_register_id}/expenses/{cash_expense_id}",  # noqa: E501
    "POST /g/{slug}/organisation/cash-registers/{cash_register_id}/expenses/{cash_expense_id}/delete": "DELETE /organisation/cash-registers/{cash_register_id}/expenses/{cash_expense_id}",  # noqa: E501
    "POST /g/{slug}/organisation/cash-registers/{cash_register_id}/history": "POST /organisation/cash-registers/{cash_register_id}/events",  # noqa: E501
    "POST /g/{slug}/organisation/cash-registers/{cash_register_id}/reopen": "POST /organisation/cash-registers/{cash_register_id}/reopen",  # noqa: E501
    "POST /g/{slug}/organisation/cash-registers/{cash_register_id}/split": "POST /organisation/cash-registers/{cash_register_id}/split",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/cash": "POST /organisation/projects/{project_id}/cash-registers",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/drinks/articles": "POST /organisation/projects/{project_id}/drinks/articles",  # noqa: E501
    "POST /g/{slug}/organisation/drink-articles/{drink_article_id}": "PUT /organisation/drink-articles/{drink_article_id}",  # noqa: E501
    "POST /g/{slug}/organisation/drink-articles/{drink_article_id}/delete": "DELETE /organisation/drink-articles/{drink_article_id}",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/drinks/copy": "POST /organisation/projects/{project_id}/drinks/copy",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/drinks/deliveries": "POST /organisation/projects/{project_id}/drinks/deliveries",  # noqa: E501
    "POST /g/{slug}/organisation/drink-deliveries/{drink_delivery_id}": "PUT /organisation/drink-deliveries/{drink_delivery_id}",  # noqa: E501
    "POST /g/{slug}/organisation/drink-deliveries/{drink_delivery_id}/delete": "DELETE /organisation/drink-deliveries/{drink_delivery_id}",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/drinks/rest": "PUT /organisation/projects/{project_id}/drinks/rest",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/drinks/history": "POST /organisation/projects/{project_id}/drinks/events",  # noqa: E501
    "POST /g/{slug}/organisation/feedback/{feedback_id}/apply": "POST /organisation/feedback/{feedback_id}/apply-to-template",  # noqa: E501
    "POST /g/{slug}/organisation/feedback/{feedback_id}/delete": "DELETE /organisation/feedback/{feedback_id}",  # noqa: E501
    "POST /g/{slug}/organisation/feedback/{feedback_id}/edit": "PATCH /organisation/feedback/{feedback_id}",  # noqa: E501
    "POST /g/{slug}/organisation/feedback/{feedback_id}/photo": "POST /organisation/feedback/{feedback_id}/photo",  # noqa: E501
    "POST /g/{slug}/organisation/feedback/{feedback_id}/status": "PATCH /organisation/feedback/{feedback_id}",  # noqa: E501
    "POST /g/{slug}/organisation/feedback/{feedback_id}/unmerge": "POST /organisation/feedback/{feedback_id}/unmerge",  # noqa: E501
    "POST /g/{slug}/organisation/helper-requests/{helper_request_id}": "PATCH /organisation/helper-requests/{helper_request_id}",  # noqa: E501
    "POST /g/{slug}/organisation/helper-requests/{helper_request_id}/delete": "DELETE /organisation/helper-requests/{helper_request_id}",  # noqa: E501
    "POST /g/{slug}/organisation/helper-requests/{helper_request_id}/status": "PATCH /organisation/helper-requests/{helper_request_id}",  # noqa: E501
    "POST /g/{slug}/organisation/helpers": "POST /organisation/helpers",
    "POST /g/{slug}/organisation/helpers/members": "POST /organisation/helpers/from-members",
    "POST /g/{slug}/organisation/helpers/import/confirm": "POST /organisation/helpers/import",
    "POST /g/{slug}/organisation/print-templates/{print_kind}": "PUT /organisation/print-templates/{print_kind}",  # noqa: E501
    "POST /g/{slug}/organisation/print-templates/{print_kind}/reset": "DELETE /organisation/print-templates/{print_kind}",  # noqa: E501
    "POST /g/{slug}/organisation/helpers/settings": "PATCH /organisation/helpers/settings",
    # The page also links helpers of the same name in one step; the API does that per helper with
    # PUT /organisation/helpers/{helper_id}/register-person
    "POST /g/{slug}/organisation/helpers/register": "POST /organisation/helpers/from-register",
    "POST /g/{slug}/organisation/helpers/{helper_id}": "PATCH /organisation/helpers/{helper_id}",
    "POST /g/{slug}/organisation/helpers/{helper_id}/register": "PUT /organisation/helpers/{helper_id}/register-person",  # noqa: E501
    "POST /g/{slug}/organisation/helpers/{helper_id}/delete": "DELETE /organisation/helpers/{helper_id}",  # noqa: E501
    "POST /g/{slug}/organisation/milestones/{milestone_id}": "PATCH /organisation/milestones/{milestone_id}",  # noqa: E501
    "POST /g/{slug}/organisation/milestones/{milestone_id}/delete": "DELETE /organisation/milestones/{milestone_id}",  # noqa: E501
    "POST /g/{slug}/organisation/milestones/{milestone_id}/reached": "PATCH /organisation/milestones/{milestone_id}",  # noqa: E501
    "POST /g/{slug}/organisation/mine/checklist-items/{checklist_item_id}/check": "POST /organisation/mine/checklist-items/{checklist_item_id}/check",  # noqa: E501
    "POST /g/{slug}/organisation/mine/{task_id}/note": "POST /organisation/mine/{task_id}/notes",
    "POST /g/{slug}/organisation/mine/{task_id}/status": "POST /organisation/mine/{task_id}/status",
    "POST /g/{slug}/organisation/notes/{note_id}": "PATCH /organisation/notes/{note_id}",
    "POST /g/{slug}/organisation/notes/{note_id}/delete": "DELETE /organisation/notes/{note_id}",
    "POST /g/{slug}/organisation/packages/{package_id}": "PATCH /organisation/packages/{package_id}",  # noqa: E501
    "POST /g/{slug}/organisation/packages/{package_id}/delete": "DELETE /organisation/packages/{package_id}",  # noqa: E501
    "POST /g/{slug}/organisation/packages/{package_id}/move": "PATCH /organisation/packages/{package_id}",  # noqa: E501
    "POST /g/{slug}/organisation/print-templates/slips/example": "POST /organisation/bring-slip-templates/example",  # noqa: E501
    "POST /g/{slug}/organisation/print-templates/slips/new": "POST /organisation/bring-slip-templates",  # noqa: E501
    "POST /g/{slug}/organisation/print-templates/slips/{slip_template_id}": "PATCH /organisation/bring-slip-templates/{slip_template_id}",  # noqa: E501
    "POST /g/{slug}/organisation/print-templates/slips/{slip_template_id}/delete": "DELETE /organisation/bring-slip-templates/{slip_template_id}",  # noqa: E501
    "POST /g/{slug}/organisation/print-templates/slips/{slip_template_id}/image": "PUT /organisation/bring-slip-templates/{slip_template_id}/image",  # noqa: E501
    "POST /g/{slug}/organisation/print-templates/slips/{slip_template_id}/image/delete": "DELETE /organisation/bring-slip-templates/{slip_template_id}/image",  # noqa: E501
    "POST /g/{slug}/organisation/projects": "POST /organisation/projects",
    "POST /g/{slug}/organisation/projects/{project_id}": "PATCH /organisation/projects/{project_id}",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/bring-categories": "POST /organisation/projects/{project_id}/bring-categories",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/checklists": "POST /organisation/projects/{project_id}/checklists",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/contacts": "POST /organisation/projects/{project_id}/contacts",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/copy": "POST /organisation/projects/{project_id}/copy",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/delete": "DELETE /organisation/projects/{project_id}",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/documents": "POST /organisation/projects/{project_id}/documents",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/feedback": "POST /organisation/projects/{project_id}/feedback",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/feedback/merge": "POST /organisation/projects/{project_id}/feedback/merge",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/info-sheet": "PUT /organisation/projects/{project_id}/info-sheet",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/info-sheet/reset": "DELETE /organisation/projects/{project_id}/info-sheet",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/milestones": "POST /organisation/projects/{project_id}/milestones",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/notes": "POST /organisation/projects/{project_id}/notes",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/packages": "POST /organisation/projects/{project_id}/packages",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/requests": "POST /organisation/projects/{project_id}/requests",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/requests/previous": "POST /organisation/projects/{project_id}/requests/previous",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/reservations": "POST /organisation/projects/{project_id}/reservations",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/reservations/checklist": "POST /organisation/projects/{project_id}/reservations/checklist",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/review": "PUT /organisation/projects/{project_id}/review",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/setlists": "POST /organisation/projects/{project_id}/setlists",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/shift": "POST /organisation/projects/{project_id}/shift",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/shift-areas": "POST /organisation/projects/{project_id}/shift-areas",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/shift-days": "POST /organisation/projects/{project_id}/shift-days",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/shift-roles": "POST /organisation/projects/{project_id}/shift-roles",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/shifts": "POST /organisation/projects/{project_id}/shift-plan/shifts",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/status": "PATCH /organisation/projects/{project_id}",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/tasks": "POST /organisation/projects/{project_id}/tasks",  # noqa: E501
    "POST /g/{slug}/organisation/projects/{project_id}/template": "POST /organisation/projects/{project_id}/template",  # noqa: E501
    "POST /g/{slug}/organisation/references/{reference_id}/delete": "DELETE /organisation/references/{reference_id}",  # noqa: E501
    "POST /g/{slug}/organisation/reservations/{reservation_id}": "PATCH /organisation/reservations/{reservation_id}",  # noqa: E501
    "POST /g/{slug}/organisation/reservations/{reservation_id}/delete": "DELETE /organisation/reservations/{reservation_id}",  # noqa: E501
    "POST /g/{slug}/organisation/shift-areas/{shift_area_id}": "PATCH /organisation/shift-areas/{shift_area_id}",  # noqa: E501
    "POST /g/{slug}/organisation/shift-areas/{shift_area_id}/delete": "DELETE /organisation/shift-areas/{shift_area_id}",  # noqa: E501
    "POST /g/{slug}/organisation/shift-assignments/{shift_assignment_id}": "PATCH /organisation/shift-assignments/{shift_assignment_id}",  # noqa: E501
    "POST /g/{slug}/organisation/shift-assignments/{shift_assignment_id}/delete": "DELETE /organisation/shift-assignments/{shift_assignment_id}",  # noqa: E501
    "POST /g/{slug}/organisation/shift-days/{shift_day_id}": "PATCH /organisation/shift-days/{shift_day_id}",  # noqa: E501
    "POST /g/{slug}/organisation/shift-days/{shift_day_id}/delete": "DELETE /organisation/shift-days/{shift_day_id}",  # noqa: E501
    "POST /g/{slug}/organisation/shift-roles/{shift_role_id}/delete": "DELETE /organisation/shift-roles/{shift_role_id}",  # noqa: E501
    "POST /g/{slug}/organisation/shifts/{shift_id}": "PATCH /organisation/shifts/{shift_id}",
    "POST /g/{slug}/organisation/shifts/{shift_id}/assignments": "POST /organisation/shifts/{shift_id}/assignments",  # noqa: E501
    "POST /g/{slug}/organisation/shifts/{shift_id}/delete": "DELETE /organisation/shifts/{shift_id}",  # noqa: E501
    "POST /g/{slug}/organisation/tasks/{task_id}": "PATCH /organisation/tasks/{task_id}",
    "POST /g/{slug}/organisation/tasks/{task_id}/delete": "DELETE /organisation/tasks/{task_id}",
    "POST /g/{slug}/organisation/tasks/{task_id}/move": "PATCH /organisation/tasks/{task_id}",
    "POST /g/{slug}/organisation/tasks/{task_id}/note": "POST /organisation/tasks/{task_id}/notes",
    "POST /g/{slug}/organisation/tasks/{task_id}/status": "PATCH /organisation/tasks/{task_id}",
    "POST /g/{slug}/organisation/templates": "POST /organisation/templates",
    "POST /g/{slug}/organisation/templates/import": "POST /organisation/templates",
    "POST /g/{slug}/organisation/templates/{template_id}": "PUT /organisation/templates/{template_id}",  # noqa: E501
    "POST /g/{slug}/organisation/templates/{template_id}/checklists": "PUT /organisation/templates/{template_id}",  # noqa: E501
    "POST /g/{slug}/organisation/templates/{template_id}/checklists/{template_checklist_id}": "PUT /organisation/templates/{template_id}",  # noqa: E501
    "POST /g/{slug}/organisation/templates/{template_id}/checklists/{template_checklist_id}/delete": "PUT /organisation/templates/{template_id}",  # noqa: E501
    "POST /g/{slug}/organisation/templates/{template_id}/delete": "DELETE /organisation/templates/{template_id}",  # noqa: E501
    "POST /g/{slug}/organisation/templates/{template_id}/milestones": "PUT /organisation/templates/{template_id}",  # noqa: E501
    "POST /g/{slug}/organisation/templates/{template_id}/milestones/{template_milestone_id}": "PUT /organisation/templates/{template_id}",  # noqa: E501
    "POST /g/{slug}/organisation/templates/{template_id}/milestones/{template_milestone_id}/delete": "PUT /organisation/templates/{template_id}",  # noqa: E501
    "POST /g/{slug}/organisation/templates/{template_id}/packages": "PUT /organisation/templates/{template_id}",  # noqa: E501
    "POST /g/{slug}/organisation/templates/{template_id}/packages/{template_package_id}": "PUT /organisation/templates/{template_id}",  # noqa: E501
    "POST /g/{slug}/organisation/templates/{template_id}/packages/{template_package_id}/delete": "PUT /organisation/templates/{template_id}",  # noqa: E501
    "POST /g/{slug}/organisation/templates/{template_id}/projects": "POST /organisation/templates/{template_id}/projects",  # noqa: E501
    "POST /g/{slug}/organisation/templates/{template_id}/tasks": "PUT /organisation/templates/{template_id}",  # noqa: E501
    "POST /g/{slug}/organisation/templates/{template_id}/tasks/{template_task_id}": "PUT /organisation/templates/{template_id}",  # noqa: E501
    "POST /g/{slug}/organisation/templates/{template_id}/tasks/{template_task_id}/delete": "PUT /organisation/templates/{template_id}",  # noqa: E501
    "POST /g/{slug}/overview/edit/reset": "DELETE /mine/blocks/preferences",
    "POST /g/{slug}/overview/edit/block/move": "PUT /mine/blocks/preferences",
    "POST /g/{slug}/overview/edit/block/visibility": "PUT /mine/blocks/preferences",
    "POST /g/{slug}/scores": "POST /scores",
    "POST /g/{slug}/scores/{score_set_id}/comments": "POST /scores/{score_set_id}/comments",
    "POST /g/{slug}/scores/{score_set_id}/comments/{comment_id}/delete": "DELETE /scores/{score_set_id}/comments/{comment_id}",  # noqa: E501
    "POST /g/{slug}/scores/{score_set_id}/delete": "DELETE /scores/{score_set_id}",
    "POST /g/{slug}/scores/{score_set_id}/edit": "PUT /scores/{score_set_id}",
    "POST /g/{slug}/scores/{score_set_id}/files": "POST /scores/{score_set_id}/files",
    "POST /g/{slug}/scores/{score_set_id}/history": "POST /scores/{score_set_id}/events",
    "POST /g/{slug}/inventory/{type_path}/{item_id}/history": "POST /inventory/items/{item_id}/events",  # noqa: E501
    "POST /g/{slug}/organisation/helper-requests/{helper_request_id}/history": "POST /organisation/helper-requests/{helper_request_id}/events",  # noqa: E501
    "POST /g/{slug}/admin/forscore": "POST /forscore-sync/read",
    "POST /g/{slug}/admin/forscore/confirm": "POST /forscore-sync",
    "POST /g/{slug}/scores/{score_set_id}/files/{file_id}/delete": "DELETE /scores/{score_set_id}/files/{file_id}",  # noqa: E501
    "POST /g/{slug}/scores/{score_set_id}/files/{file_id}/edit": "PATCH /scores/{score_set_id}/files/{file_id}",  # noqa: E501
    "POST /g/{slug}/scores/{score_set_id}/lineup": "PUT /scores/{score_set_id}/lineup",
    "POST /g/{slug}/scores/{score_set_id}/lineup/from-files": "POST /scores/{score_set_id}/lineup/from-files",  # noqa: E501
    "POST /g/{slug}/scores/{score_set_id}/lineup/{instrument_id}/delete": "PUT /scores/{score_set_id}/lineup",  # noqa: E501
    # Printed parts (#1467)
    "POST /g/{slug}/part-requests": "POST /part-requests",
    "POST /g/{slug}/part-requests/mine": "POST /part-requests/mine",
    "POST /g/{slug}/part-requests/mine/{request_id}/withdraw": "DELETE /part-requests/mine/{request_id}",  # noqa: E501
    "POST /g/{slug}/part-requests/status": "POST /part-requests/status",
    "POST /g/{slug}/part-requests/print": "GET /part-requests/print.pdf",
    "POST /g/{slug}/part-requests/{request_id}/delete": "DELETE /part-requests/{request_id}",
    "POST /g/{slug}/scores/{score_set_id}/receipt": "PUT /scores/{score_set_id}/receipt",
    "POST /g/{slug}/scores/{score_set_id}/receipt/delete": "DELETE /scores/{score_set_id}/receipt",
    "POST /g/{slug}/setlists": "POST /setlists",
    "POST /g/{slug}/setlists/{setlist_id}/copy": "POST /setlists/{setlist_id}/copy",
    "POST /g/{slug}/setlists/{setlist_id}/delete": "DELETE /setlists/{setlist_id}",
    "POST /g/{slug}/setlists/{setlist_id}/edit": "PUT /setlists/{setlist_id}",
    "POST /g/{slug}/setlists/{setlist_id}/played": "POST /setlists/{setlist_id}/played",
    "POST /g/{slug}/setlists/{setlist_id}/recordings": "PUT /setlists/{setlist_id}/recordings",
    "POST /g/{slug}/setlists/{setlist_id}/reopen": "POST /setlists/{setlist_id}/reopen",
    "POST /g/{slug}/setlists/{setlist_id}/save-template": "POST /setlists/{setlist_id}/template",
    "POST /me/avatar": "PUT /me/avatar",
    "POST /me/avatar/delete": "DELETE /me/avatar",
    "POST /me/onboarding": "PUT /me/onboarding",
    # Master data of the card index (#960, part 1)
    "POST /g/{slug}/register/values": "POST /register/values",
    "POST /g/{slug}/register/values/{value_id}": "PATCH /register/values/{value_id}",
    "POST /g/{slug}/register/values/{value_id}/archive": "PATCH /register/values/{value_id}",
    "POST /g/{slug}/register/values/{value_id}/delete": "DELETE /register/values/{value_id}",
    "POST /g/{slug}/register/values/{value_id}/move": "PUT /register/values/order",
    "POST /g/{slug}/accounting/setup/import": "POST /accounting/import/analyze",
    "POST /g/{slug}/accounting/setup/import/confirm": "POST /accounting/import/apply",
    "POST /g/{slug}/register/import": "POST /register/import/analyze",
    "POST /g/{slug}/register/import/confirm": "POST /register/import/apply",
    "POST /g/{slug}/register/import/photos": "POST /register/import/photos",
    "POST /g/{slug}/register/import/history": "POST /register/import/history/analyze",
    "POST /g/{slug}/register/import/history/confirm": "POST /register/import/history/apply",
    "POST /g/{slug}/register/lists/own": "POST /register/own-lists",
    "POST /g/{slug}/register/lists/own/{own_list_id}/edit": "PATCH /register/own-lists/{own_list_id}",  # noqa: E501
    "POST /g/{slug}/register/lists/own/{own_list_id}/copy": "POST /register/own-lists/{own_list_id}/copy",  # noqa: E501
    "POST /g/{slug}/register/lists/own/{own_list_id}/delete": "DELETE /register/own-lists/{own_list_id}",  # noqa: E501
    "POST /g/{slug}/register/fields": "POST /register/fields",
    "POST /g/{slug}/register/fields/{field_id}": "PATCH /register/fields/{field_id}",
    "POST /g/{slug}/register/fields/{field_id}/delete": "DELETE /register/fields/{field_id}",
    "POST /g/{slug}/register/fields/{field_id}/move": "PUT /register/fields/order",
    "POST /g/{slug}/register/fee-kinds": "POST /register/fee-kinds",
    "POST /g/{slug}/register/fee-kinds/honorary": "PATCH /register/fee-settings",
    "POST /g/{slug}/register/fee-kinds/settings": "PATCH /register/fee-settings",
    "POST /g/{slug}/register/fee-kinds/{fee_kind_id}": "PATCH /register/fee-kinds/{fee_kind_id}",  # noqa: E501
    "POST /g/{slug}/register/fee-kinds/{fee_kind_id}/delete": "DELETE /register/fee-kinds/{fee_kind_id}",  # noqa: E501
    "POST /g/{slug}/register/fee-runs": "POST /register/fee-runs",
    "POST /g/{slug}/register/fee-runs/{fee_run_id}": "PATCH /register/fee-runs/{fee_run_id}",
    "POST /g/{slug}/register/fee-runs/{fee_run_id}/delete": "DELETE /register/fee-runs/{fee_run_id}",  # noqa: E501
    "POST /g/{slug}/register/fee-runs/{fee_run_id}/exclusions/{person_id}": "PUT /register/fee-runs/{fee_run_id}/exclusions/{person_id}",  # noqa: E501
    "POST /g/{slug}/register/fee-runs/{fee_run_id}/close": "POST /register/fee-runs/{fee_run_id}/close",  # noqa: E501
    "POST /g/{slug}/register/fee-runs/{fee_run_id}/cancel": "POST /register/fee-runs/{fee_run_id}/cancel",  # noqa: E501
    "POST /g/{slug}/register/fee-runs/{fee_run_id}/debits/{fee_debit_id}/return": "POST /register/fee-runs/{fee_run_id}/debits/{fee_debit_id}/return",  # noqa: E501
    "POST /g/{slug}/register/fee-charges/payments": "POST /register/fee-charges/payments",
    "POST /g/{slug}/register/fee-charges/{fee_charge_id}/undo": "DELETE /register/fee-charges/{fee_charge_id}/payment",  # noqa: E501
    "POST /g/{slug}/register/fee-charges/{fee_charge_id}/waive": "POST /register/fee-charges/{fee_charge_id}/waiver",  # noqa: E501
    "POST /g/{slug}/register/fee-charges/{fee_charge_id}/unwaive": "DELETE /register/fee-charges/{fee_charge_id}/waiver",  # noqa: E501
    "POST /g/{slug}/register/fee-charges/{fee_charge_id}/collect": "PATCH /register/fee-charges/{fee_charge_id}",  # noqa: E501
    "POST /g/{slug}/register/honour-catalog": "POST /register/honour-catalog",
    "POST /g/{slug}/register/honour-catalog/defaults": "POST /register/honour-catalog/defaults",
    "POST /g/{slug}/register/honour-catalog/settings": "PATCH /register/honour-settings",
    "POST /g/{slug}/register/honour-catalog/{honour_id}": "PATCH /register/honour-catalog/{honour_id}",  # noqa: E501
    "POST /g/{slug}/register/honour-catalog/{honour_id}/delete": "DELETE /register/honour-catalog/{honour_id}",  # noqa: E501
    "POST /g/{slug}/register/honour-catalog/{honour_id}/move": "PUT /register/honour-catalog/order",
    # Own sheet of a member and of their people (#960, part 2)
    "POST /g/{slug}/register/me/address": "PATCH /register/me",
    "POST /g/{slug}/register/me/consents": "PATCH /register/me",
    "POST /g/{slug}/register/me/contacts": "POST /register/me/contacts",
    "POST /g/{slug}/register/me/contacts/{own_contact_id}/edit": "PATCH /register/me/contacts/{own_contact_id}",  # noqa: E501
    "POST /g/{slug}/register/me/contacts/{own_contact_id}/delete": "DELETE /register/me/contacts/{own_contact_id}",  # noqa: E501
    "POST /g/{slug}/register/me/photo": "POST /register/me/photo",
    "POST /g/{slug}/register/me/photo/delete": "DELETE /register/me/photo",
    "POST /g/{slug}/register/me/people/{person_id}/address": "PATCH /register/me/people/{person_id}",  # noqa: E501
    "POST /g/{slug}/register/me/people/{person_id}/consents": "PATCH /register/me/people/{person_id}",  # noqa: E501
    "POST /g/{slug}/register/me/people/{person_id}/contacts": "POST /register/me/people/{person_id}/contacts",  # noqa: E501
    "POST /g/{slug}/register/me/people/{person_id}/contacts/{own_contact_id}/edit": "PATCH /register/me/people/{person_id}/contacts/{own_contact_id}",  # noqa: E501
    "POST /g/{slug}/register/me/people/{person_id}/contacts/{own_contact_id}/delete": "DELETE /register/me/people/{person_id}/contacts/{own_contact_id}",  # noqa: E501
    "POST /g/{slug}/register/me/people/{person_id}/photo": "POST /register/me/people/{person_id}/photo",  # noqa: E501
    "POST /g/{slug}/register/me/people/{person_id}/photo/delete": "DELETE /register/me/people/{person_id}/photo",  # noqa: E501
    # People of the card index (#960, part 3)
    "POST /g/{slug}/register/admissions": "POST /register/admissions",
    "POST /g/{slug}/register/people": "POST /register/people",
    "POST /g/{slug}/register/people/{person_id}/edit": "PATCH /register/people/{person_id}",
    "POST /g/{slug}/register/people/{person_id}/contacts": "PATCH /register/people/{person_id}",
    "POST /g/{slug}/register/people/{person_id}/delete": "DELETE /register/people/{person_id}",
    "POST /g/{slug}/register/people/{person_id}/access-link": "POST /register/people/{person_id}/access-link",  # noqa: E501
    "POST /g/{slug}/register/people/{person_id}/history": "POST /register/people/{person_id}/events",  # noqa: E501
    "POST /g/{slug}/register/privacy/settings": "PUT /register/privacy",
    "POST /g/{slug}/register/privacy/{person_id}/erase": "POST /register/privacy/{person_id}/erase",  # noqa: E501
    "POST /g/{slug}/register/people/{person_id}/access-link/revoke": "DELETE /register/people/{person_id}/access-link",  # noqa: E501
    "POST /g/{slug}/register/people/{person_id}/bank": "PATCH /register/people/{person_id}/bank",
    "POST /g/{slug}/register/people/{person_id}/bank/mandates/{books_id}": "PATCH /register/people/{person_id}/bank/mandates/{books_id}",  # noqa: E501
    "POST /g/{slug}/register/people/{person_id}/bank/delete": "DELETE /register/people/{person_id}/bank",  # noqa: E501
    "POST /g/{slug}/register/people/{person_id}/consents": "PUT /register/people/{person_id}/consents",  # noqa: E501
    "POST /g/{slug}/register/people/{person_id}/fees": "POST /register/people/{person_id}/fees",
    "POST /g/{slug}/register/people/{person_id}/fees/{fee_id}": "PATCH /register/people/{person_id}/fees/{fee_id}",  # noqa: E501
    "POST /g/{slug}/register/people/{person_id}/fees/{fee_id}/delete": "DELETE /register/people/{person_id}/fees/{fee_id}",  # noqa: E501
    "POST /g/{slug}/register/people/{person_id}/fields": "PUT /register/people/{person_id}/fields",
    "POST /g/{slug}/register/people/{person_id}/honours": "POST /register/people/{person_id}/honours",  # noqa: E501
    "POST /g/{slug}/register/people/{person_id}/honours/{honour_entry_id}": "PATCH /register/people/{person_id}/honours/{honour_entry_id}",  # noqa: E501
    "POST /g/{slug}/register/people/{person_id}/honours/{honour_entry_id}/delete": "DELETE /register/people/{person_id}/honours/{honour_entry_id}",  # noqa: E501
    "POST /g/{slug}/register/people/{person_id}/periods/{period_kind}": "POST /register/people/{person_id}/{period_kind}",  # noqa: E501
    "POST /g/{slug}/register/people/{person_id}/periods/{period_kind}/switch": "POST /register/people/{person_id}/{period_kind}/switch",  # noqa: E501
    "POST /g/{slug}/register/people/{person_id}/periods/{period_kind}/{period_id}/edit": "PATCH /register/people/{person_id}/{period_kind}/{period_id}",  # noqa: E501
    "POST /g/{slug}/register/people/{person_id}/periods/{period_kind}/{period_id}/delete": "DELETE /register/people/{person_id}/{period_kind}/{period_id}",  # noqa: E501
    "POST /g/{slug}/register/people/{person_id}/photo": "POST /register/people/{person_id}/photo",
    "POST /g/{slug}/register/people/{person_id}/photo/delete": "DELETE /register/people/{person_id}/photo",  # noqa: E501
    "POST /g/{slug}/register/people/{person_id}/qualifications": "POST /register/people/{person_id}/qualifications",  # noqa: E501
    "POST /g/{slug}/register/people/{person_id}/qualifications/{qualification_entry_id}": "PATCH /register/people/{person_id}/qualifications/{qualification_entry_id}",  # noqa: E501
    "POST /g/{slug}/register/people/{person_id}/qualifications/{qualification_entry_id}/delete": "DELETE /register/people/{person_id}/qualifications/{qualification_entry_id}",  # noqa: E501
    "POST /g/{slug}/register/people/{person_id}/relations": "POST /register/people/{person_id}/relations",  # noqa: E501
    "POST /g/{slug}/register/people/{person_id}/relations/{relation_id}/delete": "DELETE /register/people/{person_id}/relations/{relation_id}",  # noqa: E501
    "POST /g/{slug}/register/people/{person_id}/teacher": "PATCH /register/people/{person_id}/teacher",  # noqa: E501
    "POST /g/{slug}/register/people/{person_id}/teacher/delete": "DELETE /register/people/{person_id}/teacher",  # noqa: E501
    "POST /g/{slug}/register/people/{person_id}/user": "PUT /register/people/{person_id}/user",
    "POST /g/{slug}/register/people/{person_id}/user/unlink": "DELETE /register/people/{person_id}/user",  # noqa: E501
    "POST /g/{slug}/register/bulk": "POST /register/people/bulk-periods",
    "POST /g/{slug}/register/changes/{notice_id}/done": "POST /register/changes/{notice_id}/done",
    "POST /g/{slug}/register/people/{person_id}/honours/{honour_entry_id}/honorary-status": "POST /register/people/{person_id}/honours/{honour_entry_id}/honorary-status",  # noqa: E501
    "POST /g/{slug}/register/honours/plan": "POST /register/honours/plan",
    "POST /g/{slug}/register/honours/award": "POST /register/honours/award",
    "POST /g/{slug}/register/honours/unplan": "POST /register/honours/unplan",
    "POST /g/{slug}/register/honours/topic": "POST /register/honours/topic",
}

# Web routes without an API route by decision, with the reason. A new entry needs a real reason of
# one of the kinds above; "no time" is a gap and goes nowhere: the route gets its API route.
EXCEPTIONS: dict[str, str] = {
    "POST /admin/accounts/{account_id}/delete": ACCOUNT_DELETION,
    "POST /admin/accounts/{account_id}/retention": RETENTION,
    "POST /admin/general/test-mail": TEST_MAIL,
    "POST /admin/reset": FACTORY_RESET,
    "POST /auth/logout": SESSION,
    "POST /demo/login": SESSION,
    "POST /g/{slug}/admin/stock-import": PREVIEW_STEP,
    "POST /g/{slug}/admin/stock-import/check": PREVIEW_STEP,
    "POST /g/{slug}/inventory/import/check": PREVIEW_STEP,
    "POST /g/{slug}/accounting/setup/import/check": PREVIEW_STEP,
    "POST /g/{slug}/register/import/check": PREVIEW_STEP,
    "POST /g/{slug}/register/import/history/check": PREVIEW_STEP,
    "POST /g/{slug}/organisation/helpers/import": PREVIEW_STEP,
    "POST /g/{slug}/organisation/helpers/import/check": PREVIEW_STEP,
    "POST /g/{slug}/inventory/scan": LOOKUP_STEP,
    "POST /g/{slug}/admin/forscore/check": PREVIEW_STEP,
    "POST /g/{slug}/inventory/{type_path}/{item_id}/part-candidates": PREVIEW_STEP,
    "POST /g/{slug}/register/people/{person_id}/access-link/sheet.pdf": PRINT,
    "POST /register/link/{token}": CLAIM_STEP,
    "POST /mcp": MCP_DOWN,
    "POST /.well-known/oauth-protected-resource{rest:path}": MCP_DOWN,
    "POST /mcp/token": MCP_DOWN,
    "POST /.well-known/oauth-authorization-server{rest:path}": MCP_DOWN,
    "POST /mcp/.well-known/openid-configuration": MCP_DOWN,
}

# Follow-up issue per area of KNOWN_GAPS (below), all of the milestone "API-Parität".
GAP_ISSUES: dict[str, int] = {}

# Web routes without an API route yet, grouped by area. Every gap is closed since #960; the table
# stays empty: a new web action gets its API route in its own pull request (rule "Pflicht im
# selben PR" of the repository).
KNOWN_GAPS: dict[str, list[str]] = {}

# Never raise this number (the test demands the exact value). A new web action needs its API
# route, so the gaps may not grow.
MAX_KNOWN_GAPS = 0


def web_post_routes() -> set[str]:
    """Collects every route of the web UI that writes.

    :return: Keys like ``"POST /g/{slug}/scores"``; routes of the API are skipped.
    """
    keys: set[str] = set()
    for router in ALL_ROUTERS:
        for route in iter_routes(router):
            if "POST" in (route.methods or ()) and not route.path.startswith(API_PREFIX):
                keys.add(f"POST {route.path}")
    return keys


def gap_routes() -> list[str]:
    """Lists the routes of ``KNOWN_GAPS``.

    :return: Every web route listed in ``KNOWN_GAPS``.
    """
    return [route for routes in KNOWN_GAPS.values() for route in routes]


def test_every_web_action_has_an_api_route_an_exception_or_a_known_gap() -> None:
    """A new web action fails the test until it is sorted into one of the three tables."""
    listed = set(COVERED) | set(EXCEPTIONS) | set(gap_routes())
    new = sorted(web_post_routes() - listed)

    assert not new, (
        f"{len(new)} Web-Aktion(en) ohne API-Route: {new}. Jede schreibende Web-Route bekommt im "
        "selben PR eine API-Route (/api/v1), Web und API rufen dieselbe Funktion im Fachmodul. "
        "Dann die Web-Route mit der API-Route in COVERED eintragen. Nur wenn es keine API-Route "
        "geben darf (Sitzung, Werkszustand, Zwischenschritt eines Assistenten), in EXCEPTIONS "
        "mit Grund. KNOWN_GAPS ist für neue Routen tabu (docs/architektur/web-api-und-dateien.md)."
    )


def test_no_entry_points_to_a_web_route_that_is_gone() -> None:
    """An entry for a web route that is gone is stale and has to leave the tables."""
    stale = sorted((set(COVERED) | set(EXCEPTIONS) | set(gap_routes())) - web_post_routes())

    assert not stale, (
        f"Einträge für Web-Routen, die es nicht mehr gibt: {stale}. Aus COVERED, EXCEPTIONS oder "
        "KNOWN_GAPS entfernen bzw. auf den neuen Pfad ändern."
    )


def test_a_web_route_is_listed_in_one_table_only() -> None:
    """A web route stands in exactly one table, and once in ``KNOWN_GAPS``."""
    gaps = gap_routes()
    twice = sorted({route for route in gaps if gaps.count(route) > 1})
    both = sorted(
        (set(COVERED) & set(EXCEPTIONS))
        | (set(COVERED) & set(gaps))
        | (set(EXCEPTIONS) & set(gaps))
    )

    assert not twice + both, (
        f"Mehrfach eingetragen: {twice + both}. Eine Web-Route steht in genau einer Tabelle; ist "
        "die Lücke geschlossen, wird sie aus KNOWN_GAPS gestrichen."
    )


@OPENAPI_PATHS
def test_every_covering_api_route_exists(app: FastAPI) -> None:
    """Every API route named in ``COVERED`` exists in the app."""
    missing = sorted(
        {f"{web} -> {api}" for web, api in COVERED.items() if api not in api_routes(app)}
    )

    assert not missing, f"COVERED nennt API-Routen, die es nicht gibt: {missing}"


def test_every_exception_has_a_reason() -> None:
    """An exception without a real reason is a gap in disguise."""
    assert all(len(reason) > 20 for reason in EXCEPTIONS.values())


def test_every_gap_area_has_a_follow_up_issue() -> None:
    """Each area of ``KNOWN_GAPS`` names the issue that closes it."""
    assert set(KNOWN_GAPS) == set(GAP_ISSUES)


def test_known_gaps_only_shrink() -> None:
    """The number of gaps equals ``MAX_KNOWN_GAPS``, which only goes down with a closed gap."""
    assert len(gap_routes()) == MAX_KNOWN_GAPS, (
        f"{len(gap_routes())} Lücken, MAX_KNOWN_GAPS ist {MAX_KNOWN_GAPS}. Schließt eine Lücke, "
        "wird die Zahl gesenkt. Neue Web-Aktionen brauchen eine API-Route, KNOWN_GAPS wächst nicht."
    )
