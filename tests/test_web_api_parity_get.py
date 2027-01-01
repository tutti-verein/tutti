# SPDX-License-Identifier: AGPL-3.0-or-later
# The tables below list routes as they are, one per line: long paths are fine here.
# ruff: noqa: E501
"""Guard test: every reading page of the web UI shows only data that the API gives too (#928).

Second part of the API parity (#917, decision of 2026-12-16): ``tests/test_web_api_parity.py``
covers what the UI writes, this test covers what it shows. It lists every ``GET`` route of the
web UI and sorts it into one of three tables:

* ``COVERED``: the API ``GET`` route that gives the data of the page (value: method and path of
  ``/api/v1`` without the prefix and ``/g/{slug}``, as in ``tests/test_mcp_api_coverage.py``).
  The test checks that the route exists. Which route fits was decided page by page from the data
  the page shows, several web routes may share one API route (a list and its fragment, a page and
  its download).
* ``EXCEPTIONS``: no data of its own by decision, with the reason: forms, fragments of a form,
  navigation, files of the design, login, operations, print views and the public pages.
* ``KNOWN_GAPS``: the page shows data the API does not give, grouped by area with the follow-up
  issue of the milestone "API-Parität". The table only shrinks: a new page gets its API route in
  the same pull request.

No HTML in the API and no fields only for the looks (colors, texts of the UI).
"""

from fastapi import FastAPI

from tests.helpers import iter_routes
from tests.test_mcp_api_coverage import OPENAPI_PATHS, api_routes
from tutti.main import ALL_ROUTERS

API_PREFIX = "/api/v1/"

# Reasons for ``EXCEPTIONS``; each one is a decision, not a to-do
REASONS = {
    "FORM": (
        "form or confirmation page (new, edit, copy, upload, remove): it shows the object that the "
        "API reads with its own GET, the empty form is a matter of the UI and the change goes "
        "through the write route"
    ),
    "FRAGMENT": (
        "htmx fragment that fills part of a form (search hits, a proposal computed from the input "
        "of the form); the API lists and searches with the parameters of its list routes"
    ),
    "NAVIGATION": "entry or redirect to another page, no data of its own",
    "ASSET": (
        "file of the design (style sheet, font, logo, avatar, manifest, preview of the design); "
        "the API gives colors and settings as data, not the rendered files"
    ),
    "AUTH": "login and logout of the browser session; the API has bearer tokens (see the write routes)",
    "OPS": "health check and metrics of the operation, not part of the product API (`GET /ping`)",
    "FEED": (
        "calendar feed read by a calendar app with a secret token and without login; the API "
        "manages the link with `GET /me/calendar`"
    ),
    "PUBLIC": (
        "public view of a shared setlist by link token, without login; the API reads the setlist "
        "and its link with login"
    ),
    "PRINT": (
        "print view, label sheet or export file of data the API gives as JSON; the layout of the "
        "paper is a matter of the UI"
    ),
}

# Web route -> the API route that gives the same data
COVERED: dict[str, str] = {
    "GET /accounts/{account_id}": "GET /accounts",
    "GET /accounts/{account_id}/books": "GET /accounts/{account_id}/books",
    "GET /accounts/{account_id}/exports/{export_id}/download": "GET /accounts/{account_id}/exports/{export_id}/download",
    "GET /accounts/{account_id}/stats.csv": "GET /accounts/{account_id}/stats",
    "GET /admin/accounts": "GET /admin/accounts",
    "GET /admin/accounts/{account_id}": "GET /admin/accounts/{account_id}",
    "GET /admin/catalog": "GET /admin/catalog",
    "GET /admin/general": "GET /admin/general",
    "GET /admin/groups": "GET /admin/groups",
    "GET /admin/catalog/{piece_id}": "GET /admin/catalog",
    "GET /admin/instruments": "GET /admin/instruments",
    "GET /admin/quotas": "GET /admin/quota-profiles",
    "GET /admin/stats": "GET /admin/stats",
    "GET /admin/quotas/{profile_id}": "GET /admin/quota-profiles",
    "GET /g/{slug}/addresses": "GET /addresses",
    "GET /g/{slug}/committee/letter-templates": "GET /committee/letter-templates",
    "GET /g/{slug}/committee/letters": "GET /committee/letters",
    "GET /g/{slug}/committee/letters/{letter_id}": "GET /committee/letters/{letter_id}",
    "GET /g/{slug}/committee/letters/{letter_id}/edit": "GET /committee/letters/{letter_id}",
    "GET /g/{slug}/committee/letters/{letter_id}/history": "GET /committee/letters/{letter_id}/events",  # noqa: E501
    "GET /g/{slug}/committee/letters/{letter_id}/pdf": "GET /committee/letters/{letter_id}/pdf",
    "GET /g/{slug}/committee/appointments": "GET /committee/appointments",
    "GET /g/{slug}/committee/assemblies": "GET /committee/assemblies",
    "GET /g/{slug}/committee/assemblies/{meeting_id}": "GET /committee/assemblies/{meeting_id}",
    "GET /g/{slug}/committee/assemblies/{meeting_id}/invitation.pdf": "GET /committee/assemblies/{meeting_id}/invitation.pdf",
    "GET /g/{slug}/committee/assemblies/{meeting_id}/invitation.txt": "GET /committee/assemblies/{meeting_id}/invitation",
    "GET /g/{slug}/committee/assemblies/{meeting_id}/minutes.pdf": "GET /committee/assemblies/{meeting_id}/minutes.pdf",
    "GET /g/{slug}/committee/meetings/{meeting_id}/invitation": "GET /committee/meetings/{meeting_id}/invitation",
    "GET /g/{slug}/committee/meetings/{meeting_id}/invitation.pdf": "GET /committee/meetings/{meeting_id}/invitation.pdf",
    "GET /g/{slug}/committee/meetings/{meeting_id}/invitation.txt": "GET /committee/meetings/{meeting_id}/invitation",
    "GET /g/{slug}/committee/birthdays": "GET /committee/birthdays",
    "GET /g/{slug}/committee/bylaws": "GET /committee/bylaws",
    "GET /g/{slug}/committee/satzung": "GET /committee/bylaws",
    "GET /g/{slug}/committee/bylaws/{committee_bylaw_id}": "GET /committee/bylaws/{bylaw_id}",
    "GET /g/{slug}/committee/satzung/{bylaw_id}": "GET /committee/bylaws/{bylaw_id}",
    "GET /g/{slug}/committee/satzung/{bylaw_id}/current.pdf": "GET /committee/bylaws/{bylaw_id}/current.pdf",
    "GET /g/{slug}/committee/bylaws/{committee_bylaw_id}/versions/{committee_bylaw_version_id}": "GET /committee/bylaws/{bylaw_id}/versions/{version_id}",
    "GET /g/{slug}/committee/satzung/{bylaw_id}/versions/{version_id}": "GET /committee/bylaws/{bylaw_id}/versions/{version_id}",
    "GET /g/{slug}/committee/satzung/{bylaw_id}/versions/{version_id}.pdf": "GET /committee/bylaws/{bylaw_id}/versions/{version_id}.pdf",
    "GET /g/{slug}/committee/satzung/{bylaw_id}/compare": "GET /committee/bylaws/{bylaw_id}/versions/{version_id}/diff",
    "GET /g/{slug}/committee/satzung/{bylaw_id}/compare.pdf": "GET /committee/bylaws/{bylaw_id}/versions/{version_id}/diff.pdf",
    "GET /g/{slug}/committee/decisions": "GET /committee/decisions",
    "GET /g/{slug}/committee/decisions.csv": "GET /committee/decisions.csv",
    "GET /g/{slug}/committee/documents/{committee_document_id}/file": "GET /committee/documents/{committee_document_id}/file",
    "GET /g/{slug}/committee/documents/{committee_document_id}/preview": "GET /committee/documents/{committee_document_id}/preview",
    "GET /g/{slug}/committee/elections": "GET /committee/elections-due",
    "GET /g/{slug}/committee/meetings/{meeting_id}/items/{committee_item_id}/projects/{committee_item_link_id}/stand": "GET /committee/items/{committee_item_id}/links/{committee_item_link_id}/status",
    "GET /g/{slug}/committee/meetings/{meeting_id}/project-search": "GET /committee/linkable-projects",
    "GET /g/{slug}/committee/meetings": "GET /committee/meetings",
    "GET /g/{slug}/committee/meetings/{meeting_id}": "GET /committee/meetings/{meeting_id}",
    "GET /g/{slug}/committee/meetings/{meeting_id}/quorum": "GET /committee/meetings/{meeting_id}",
    "GET /g/{slug}/committee/meetings/{meeting_id}/agenda.pdf": "GET /committee/meetings/{meeting_id}/agenda.pdf",
    "GET /g/{slug}/committee/meetings/{meeting_id}/history": "GET /committee/meetings/{meeting_id}/events",
    "GET /g/{slug}/committee/meetings/{meeting_id}/minutes": "GET /committee/meetings/{meeting_id}/minutes",
    "GET /g/{slug}/committee/meetings/{meeting_id}/minutes.pdf": "GET /committee/meetings/{meeting_id}/minutes.pdf",
    "GET /g/{slug}/committee/meetings/{meeting_id}/sign": "GET /committee/meetings/{meeting_id}/signatures",
    "GET /g/{slug}/committee/meetings/{meeting_id}/verify": "GET /committee/meetings/{meeting_id}/verify",
    "GET /g/{slug}/committee/meetings/{meeting_id}/versions/{meeting_version_id}": "GET /committee/meetings/{meeting_id}/versions/{meeting_version_id}/minutes",
    "GET /g/{slug}/committee/mine": "GET /committee/mine/tasks",
    "GET /g/{slug}/committee/offices": "GET /committee/offices",
    "GET /g/{slug}/committee/office-history": "GET /committee/offices/history",
    "GET /g/{slug}/committee/offices/{office_id}/history": "GET /committee/offices/{office_id}/events",
    "GET /g/{slug}/committee": "GET /committee/overview",
    "GET /g/{slug}/committee/rubrics": "GET /committee/rubrics",
    "GET /g/{slug}/committee/rubrics/{rubric_id}/history": "GET /committee/rubrics/{rubric_id}/events",
    "GET /g/{slug}/committee/search": "GET /committee/search",
    "GET /g/{slug}/committee/seats": "GET /committee/seats",
    "GET /g/{slug}/committee/seats/{seat_id}/history": "GET /committee/seats/{seat_id}/events",
    "GET /g/{slug}/committee/tasks": "GET /committee/tasks",
    "GET /g/{slug}/committee/templates": "GET /committee/templates",
    "GET /g/{slug}/committee/templates/{committee_template_id}": "GET /committee/templates/{committee_template_id}",
    "GET /g/{slug}/committee/templates/{committee_template_id}/history": "GET /committee/templates/{committee_template_id}/events",
    "GET /g/{slug}/committee/topics": "GET /committee/topics",
    "GET /g/{slug}/committee/topics/{topic_id}": "GET /committee/topics/{topic_id}",
    "GET /demo": "GET /demo/users",
    "GET /g/{slug}/admin/export/allgemein": "GET /export/{module}",
    "GET /g/{slug}/admin/export/ausschuss": "GET /export/{module}",
    "GET /g/{slug}/admin/export/buchhaltung": "GET /export/{module}",
    "GET /g/{slug}/admin/export/import": "GET /export/{module}",
    "GET /g/{slug}/admin/export/inventar": "GET /export/{module}",
    "GET /g/{slug}/admin/export/noten": "GET /export/{module}",
    "GET /g/{slug}/admin/export/organisation": "GET /export/{module}",
    "GET /g/{slug}/admin/export/allgemein/{module_export_id}/download": "GET /export/{module}/{module_export_id}/download",
    "GET /g/{slug}/admin/export/ausschuss/{module_export_id}/download": "GET /export/{module}/{module_export_id}/download",
    "GET /g/{slug}/admin/export/buchhaltung/{module_export_id}/download": "GET /export/{module}/{module_export_id}/download",
    "GET /g/{slug}/admin/export/import/{module_export_id}/download": "GET /export/{module}/{module_export_id}/download",
    "GET /g/{slug}/admin/export/inventar/{module_export_id}/download": "GET /export/{module}/{module_export_id}/download",
    "GET /g/{slug}/admin/export/noten/{module_export_id}/download": "GET /export/{module}/{module_export_id}/download",
    "GET /g/{slug}/admin/export/organisation/{module_export_id}/download": "GET /export/{module}/{module_export_id}/download",
    "GET /g/{slug}/folder/{setlist_id}": "GET /folder/{setlist_id}",
    "GET /g/{slug}/folder/{setlist_id}/download": "GET /folder/{setlist_id}/download",
    "GET /g/{slug}/folder/{setlist_id}/exports/{export_id}": "GET /folder/{setlist_id}/exports/{export_id}",
    "GET /g/{slug}/folder/{setlist_id}/exports/{export_id}/file": "GET /folder/{setlist_id}/exports/{export_id}/file",
    "GET /g/{slug}/folder/{setlist_id}/forscore.4ss": "GET /folder/{setlist_id}/forscore",
    "GET /g/{slug}/admin/imports": "GET /imports",
    "GET /g/{slug}/admin/imports/jobs": "GET /imports",
    "GET /g/{slug}/admin/imports/{job_id}": "GET /imports/{job_id}",
    "GET /g/{slug}/admin/imports/{job_id}/pages/{page}/preview.png": "GET /imports/{job_id}/pages/{page}/preview.png",
    "GET /g/{slug}/admin/instruments": "GET /instruments",
    "GET /g/{slug}/inventory/categories": "GET /inventory/categories",
    "GET /g/{slug}/inventory/counts": "GET /inventory/counts",
    "GET /g/{slug}/inventory/counts/{count_id}": "GET /inventory/counts/{count_id}",
    "GET /g/{slug}/inventory/export": "GET /inventory/export",
    "GET /g/{slug}/inventory/{type_path}": "GET /inventory/items",
    "GET /g/{slug}/inventory/mine/{item_id}": "GET /inventory/items/{item_id}",
    "GET /g/{slug}/inventory/{type_path}/{item_id}": "GET /inventory/items/{item_id}",
    "GET /g/{slug}/inventory/{type_path}/{item_id}/attachments/{attachment_id}/file": "GET /inventory/items/{item_id}/attachments/{attachment_id}/file",
    "GET /g/{slug}/inventory/{type_path}/{item_id}/attachments/{attachment_id}/preview": "GET /inventory/items/{item_id}/attachments/{attachment_id}/preview",
    "GET /g/{slug}/inventory/{type_path}/{item_id}/history": "GET /inventory/items/{item_id}/events",
    "GET /g/{slug}/inventory/{type_path}/{item_id}/part-candidates": "GET /inventory/items/{item_id}/part-candidates",
    "GET /g/{slug}/inventory/maintenance": "GET /inventory/maintenance",
    "GET /g/{slug}/inventory/mine": "GET /inventory/mine",
    "GET /g/{slug}/inventory/mine/statement.pdf": "GET /inventory/mine/statement",
    "GET /g/{slug}/inventory/shares": "GET /inventory/shares",
    "GET /g/{slug}/inventory/locations": "GET /inventory/value-lists",
    "GET /g/{slug}/inventory/labels": "GET /labels/layouts",
    "GET /g/{slug}/scores/labels": "GET /labels/layouts",
    "GET /l/{code}": "GET /links/{code}",
    "GET /l/{code}/qr.png": "GET /links/{code}/qr",
    "GET /l/{code}/qr.svg": "GET /links/{code}/qr",
    "GET /g/{slug}/admin/loan-terms": "GET /loan-terms",
    "GET /g/{slug}/loans": "GET /loans",
    "GET /g/{slug}/loans/people": "GET /loans/people",
    "GET /g/{slug}/loans/people/loans/{loan_id}": "GET /loans/people/loans/{loan_id}",
    "GET /g/{slug}/loans/people/loans/{loan_id}/statement.pdf": "GET /loans/people/loans/{loan_id}/statement",
    "GET /g/{slug}/loans/people/members/{membership_id}": "GET /loans/people/members/{membership_id}",
    "GET /g/{slug}/loans/people/members/{membership_id}/statement.pdf": "GET /loans/people/members/{membership_id}/statement",
    "GET /g/{slug}/loans/{loan_id}/handover": "GET /loans/{loan_id}/handover",
    "GET /g/{slug}/loans/{loan_id}/receipt.pdf": "GET /loans/{loan_id}/receipt",
    "GET /g/{slug}/loans/{loan_id}/slip.pdf": "GET /loans/{loan_id}/slip",
    "GET /": "GET /me",
    "GET /me/avatar": "GET /me/avatar",
    "GET /g/{slug}/admin/members": "GET /members",
    "GET /g/{slug}/mine/tasks": "GET /mine/tasks",
    "GET /g/{slug}/organisation/bring-categories/{bring_category_id}": "GET /organisation/bring-categories/{bring_category_id}",
    "GET /g/{slug}/organisation/print-templates/slips/{slip_template_id}": "GET /organisation/bring-slip-templates/{slip_template_id}",
    "GET /g/{slug}/organisation/print-templates/slips/{slip_template_id}/{side}.png": "GET /organisation/bring-slip-templates/{slip_template_id}/image",
    "GET /g/{slug}/organisation/checklists/{checklist_id}": "GET /organisation/checklists/{checklist_id}",
    "GET /g/{slug}/organisation/contacts": "GET /organisation/contacts",
    "GET /g/{slug}/organisation/contacts/{contact_id}": "GET /organisation/contacts/{contact_id}",
    "GET /g/{slug}/organisation/documents/{document_id}/file": "GET /organisation/documents/{document_id}/file",
    "GET /g/{slug}/organisation/documents/{document_id}/preview": "GET /organisation/documents/{document_id}/preview",
    "GET /g/{slug}/organisation/cash-registers/{cash_register_id}": "GET /organisation/cash-registers/{cash_register_id}",
    "GET /g/{slug}/organisation/cash-registers/{cash_register_id}/files/{cash_file_id}": "GET /organisation/cash-registers/{cash_register_id}/files/{cash_file_id}",
    "GET /g/{slug}/organisation/cash-registers/{cash_register_id}/history": "GET /organisation/cash-registers/{cash_register_id}/events",
    "GET /g/{slug}/organisation/cash-registers/{cash_register_id}/sheet.pdf": "GET /organisation/cash-registers/{cash_register_id}/sheet",
    "GET /g/{slug}/organisation/projects/{project_id}/cash": "GET /organisation/projects/{project_id}/cash-registers",
    "GET /g/{slug}/organisation/projects/{project_id}/drinks": "GET /organisation/projects/{project_id}/drinks",
    "GET /g/{slug}/organisation/projects/{project_id}/drinks/sheet.pdf": "GET /organisation/projects/{project_id}/drinks/sheet",
    "GET /g/{slug}/organisation/projects/{project_id}/drinks/history": "GET /organisation/projects/{project_id}/drinks/events",
    "GET /g/{slug}/organisation/feedback/{feedback_id}/photos/{photo_id}/file": "GET /organisation/feedback/{feedback_id}/photos/{photo_id}/file",
    "GET /g/{slug}/organisation/feedback/{feedback_id}/photos/{photo_id}/preview": "GET /organisation/feedback/{feedback_id}/photos/{photo_id}/preview",
    "GET /g/{slug}/organisation/helper-requests/{helper_request_id}": "GET /organisation/helper-requests/{helper_request_id}",
    "GET /g/{slug}/organisation/helper-requests/{helper_request_id}/history": "GET /organisation/helper-requests/{helper_request_id}/events",
    "GET /g/{slug}/organisation/helpers": "GET /organisation/helpers",
    "GET /g/{slug}/organisation/helpers/settings": "GET /organisation/helpers/settings",
    "GET /g/{slug}/organisation/helpers/{helper_id}": "GET /organisation/helpers/{helper_id}",
    "GET /g/{slug}/organisation/helpers/members": "GET /organisation/members",
    "GET /g/{slug}/organisation/mine": "GET /organisation/mine",
    "GET /g/{slug}/organisation/mine/info-sheet.pdf": "GET /organisation/mine/info-sheet.pdf",
    "GET /g/{slug}/organisation/print-templates": "GET /organisation/print-templates",
    "GET /g/{slug}/organisation/projects": "GET /organisation/projects",
    "GET /g/{slug}/organisation/projects/{project_id}": "GET /organisation/projects/{project_id}",
    "GET /g/{slug}/organisation/projects/{project_id}/bring-list": "GET /organisation/projects/{project_id}/bring-list",
    "GET /g/{slug}/organisation/projects/{project_id}/bring-slips.pdf": "GET /organisation/projects/{project_id}/bring-slips.pdf",
    "GET /g/{slug}/organisation/projects/{project_id}/history": "GET /organisation/projects/{project_id}/events",
    "GET /g/{slug}/organisation/projects/{project_id}/feedback": "GET /organisation/projects/{project_id}/feedback",
    "GET /g/{slug}/organisation/projects/{project_id}/info-sheet": "GET /organisation/projects/{project_id}/info-sheet",
    "GET /g/{slug}/organisation/projects/{project_id}/info-sheets.pdf": "GET /organisation/projects/{project_id}/info-sheets.pdf",
    "GET /g/{slug}/organisation/projects/{project_id}/requests": "GET /organisation/projects/{project_id}/requests",
    "GET /g/{slug}/organisation/projects/{project_id}/requests/export": "GET /organisation/projects/{project_id}/requests/export",
    "GET /g/{slug}/organisation/projects/{project_id}/review": "GET /organisation/projects/{project_id}/review",
    "GET /g/{slug}/organisation/projects/{project_id}/shift": "GET /organisation/projects/{project_id}/shift-plan",
    "GET /g/{slug}/organisation/projects/{project_id}/shifts": "GET /organisation/projects/{project_id}/shift-plan",
    "GET /g/{slug}/organisation/projects/{project_id}/shifts/roles": "GET /organisation/projects/{project_id}/shift-plan",
    "GET /g/{slug}/organisation/projects/{project_id}/shifts/setup": "GET /organisation/projects/{project_id}/shift-plan",
    "GET /g/{slug}/organisation/projects/{project_id}/shifts.pdf": "GET /organisation/projects/{project_id}/shift-plan.pdf",
    "GET /g/{slug}/organisation/projects/{project_id}/shifts/people": "GET /organisation/projects/{project_id}/shift-plan/people",
    "GET /g/{slug}/organisation/projects/{project_id}/timeline": "GET /organisation/projects/{project_id}/timeline",
    "GET /g/{slug}/organisation/projects/{project_id}/timeline.pdf": "GET /organisation/projects/{project_id}/timeline",
    "GET /g/{slug}/organisation/tasks": "GET /organisation/tasks",
    "GET /g/{slug}/organisation/tasks/{task_id}/history": "GET /organisation/tasks/{task_id}/events",
    "GET /g/{slug}/organisation/templates": "GET /organisation/templates",
    "GET /g/{slug}/organisation/templates/{template_id}": "GET /organisation/templates/{template_id}",
    "GET /g/{slug}/organisation/templates/{template_id}/export.json": "GET /organisation/templates/{template_id}",
    "GET /g/{slug}/organisation/templates/{template_id}/checklists/{template_checklist_id}": "GET /organisation/templates/{template_id}",
    "GET /g/{slug}/organisation/templates/{template_id}/milestones/{template_milestone_id}": "GET /organisation/templates/{template_id}",
    "GET /g/{slug}/organisation/templates/{template_id}/packages/{template_package_id}": "GET /organisation/templates/{template_id}",
    "GET /g/{slug}/organisation/templates/{template_id}/tasks/{template_task_id}": "GET /organisation/templates/{template_id}",
    "GET /g/{slug}": "GET /mine/blocks",
    "GET /g/{slug}/profile/calendar": "GET /me/calendar",
    "GET /g/{slug}/inventory": "GET /inventory/overview",
    "GET /g/{slug}/music": "GET /music/overview",
    "GET /g/{slug}/organisation": "GET /organisation/overview",
    "GET /g/{slug}/overview/edit": "GET /mine/blocks",
    "GET /g/{slug}/pieces/suggest": "GET /pieces/suggest",
    "GET /g/{slug}/profile": "GET /profile/instruments",
    "GET /g/{slug}/admin/roles": "GET /roles",
    "GET /g/{slug}/admin/roles/{role_id}": "GET /roles",
    "GET /g/{slug}/admin/members/{membership_id}/roles": "GET /roles",
    "GET /g/{slug}/admin/roles/log": "GET /roles/log",
    "GET /g/{slug}/admin/change-log": "GET /change-log",
    "GET /g/{slug}/admin/change-log.csv": "GET /change-log.csv",
    "GET /g/{slug}/scores": "GET /scores",
    "GET /g/{slug}/scores/{score_set_id}": "GET /scores/{score_set_id}",
    "GET /g/{slug}/scores/{score_set_id}/history": "GET /scores/{score_set_id}/events",
    "GET /g/{slug}/scores/{score_set_id}/files/{file_id}": "GET /scores/{score_set_id}/files/{file_id}",
    "GET /g/{slug}/part-requests": "GET /part-requests",
    "GET /g/{slug}/part-requests/mine": "GET /part-requests/mine",
    "GET /g/{slug}/part-requests/print.pdf": "GET /part-requests/print.pdf",
    "GET /g/{slug}/scores/{score_set_id}/receipt": "GET /scores/{score_set_id}/receipt",
    "GET /g/{slug}/admin/setlist-templates": "GET /setlist-templates",
    "GET /g/{slug}/admin/setlist-types": "GET /setlist-types",
    "GET /g/{slug}/folder": "GET /setlists",
    "GET /g/{slug}/repertoire": "GET /setlists",
    "GET /g/{slug}/setlists": "GET /setlists",
    "GET /g/{slug}/setlists/{setlist_id}": "GET /setlists/{setlist_id}",
    "GET /g/{slug}/setlists/{setlist_id}/history": "GET /setlists/{setlist_id}/events",
    "GET /g/{slug}/setlists/{setlist_id}/gema.csv": "GET /setlists/{setlist_id}/gema.csv",
    "GET /g/{slug}/setlists/{setlist_id}/toc.pdf": "GET /setlists/{setlist_id}/toc",
    "GET /g/{slug}/admin/settings": "GET /settings",
    "GET /g/{slug}/admin/shops": "GET /shops",
    "GET /g/{slug}/admin/stats": "GET /stats",
    "GET /g/{slug}/admin/stats.csv": "GET /stats",
    "GET /g/{slug}/suggest/{field}": "GET /suggest/{field}",
    "GET /g/{slug}/admin/usage": "GET /usage",
    "GET /g/{slug}/admin/export/mitglieder": "GET /export/{module}",
    "GET /g/{slug}/admin/export/mitglieder/{module_export_id}/download": "GET /export/{module}/{module_export_id}/download",
    "GET /g/{slug}/organisation/helpers/register": "GET /organisation/helpers/register-candidates",
    "GET /g/{slug}/register": "GET /register/upcoming",
    "GET /g/{slug}/accounting": "GET /accounting/overview",
    "GET /g/{slug}/accounting/search": "GET /accounting/search",
    "GET /g/{slug}/accounting/entries": "GET /accounting/entries",
    "GET /g/{slug}/accounting/entries/{accounting_entry_id}": "GET /accounting/entries/{accounting_entry_id}",  # noqa: E501
    "GET /g/{slug}/accounting/entries/{accounting_entry_id}/history": "GET /accounting/entries/{accounting_entry_id}/events",  # noqa: E501
    "GET /g/{slug}/accounting/locking": "GET /accounting/locking",
    "GET /g/{slug}/accounting/locking/log": "GET /accounting/audit-log",
    "GET /g/{slug}/accounting/money-accounts/{money_account_id}": "GET /accounting/money-accounts/{money_account_id}/ledger",  # noqa: E501
    "GET /g/{slug}/accounting/documents": "GET /accounting/documents",
    "GET /g/{slug}/accounting/documents/{accounting_document_id}": "GET /accounting/documents/{accounting_document_id}",  # noqa: E501
    "GET /g/{slug}/accounting/documents/{accounting_document_id}/file": "GET /accounting/documents/{accounting_document_id}/file",  # noqa: E501
    "GET /g/{slug}/accounting/documents/{accounting_document_id}/history": "GET /accounting/documents/{accounting_document_id}/events",  # noqa: E501
    "GET /g/{slug}/accounting/setup": "GET /accounting/setup/settings",
    "GET /g/{slug}/accounting/setup/ledger-accounts": "GET /accounting/setup/ledger-accounts",
    "GET /g/{slug}/accounting/setup/money-accounts": "GET /accounting/setup/money-accounts",
    "GET /g/{slug}/accounting/setup/cost-centers": "GET /accounting/setup/cost-centers",
    "GET /g/{slug}/accounting/setup/recurring-entries": "GET /accounting/setup/recurring-entries",
    "GET /g/{slug}/accounting/setup/recurring-entries/{recurring_entry_id}": "GET /accounting/setup/recurring-entries/{recurring_entry_id}",  # noqa: E501
    "GET /g/{slug}/accounting/bank": "GET /accounting/bank-transactions",
    "GET /g/{slug}/accounting/bank/transactions/{bank_transaction_id}": "GET /accounting/bank-transactions/{bank_transaction_id}",  # noqa: E501
    "GET /g/{slug}/accounting/bank/imports": "GET /accounting/bank-imports",
    "GET /g/{slug}/accounting/proposals": "GET /accounting/proposals",
    "GET /g/{slug}/accounting/proposals/{accounting_proposal_id}": "GET /accounting/proposals/{accounting_proposal_id}",  # noqa: E501
    "GET /g/{slug}/accounting/my-expenses": "GET /accounting/my-expenses",
    "GET /g/{slug}/accounting/my-expenses/drafts/{accounting_expense_draft_id}": "GET /accounting/my-expenses/drafts/{accounting_expense_draft_id}",
    "GET /g/{slug}/accounting/my-expenses/drafts/{accounting_expense_draft_id}/file": "GET /accounting/my-expenses/drafts/{accounting_expense_draft_id}/file",  # noqa: E501
    "GET /g/{slug}/accounting/my-expenses/{accounting_expense_claim_id}": "GET /accounting/my-expenses/{accounting_expense_claim_id}",  # noqa: E501
    "GET /g/{slug}/accounting/my-expenses/{accounting_expense_claim_id}/file": "GET /accounting/my-expenses/{accounting_expense_claim_id}/file",  # noqa: E501
    "GET /g/{slug}/accounting/expenses": "GET /accounting/expenses",
    "GET /g/{slug}/accounting/expenses/{accounting_expense_claim_id}": "GET /accounting/expenses/{accounting_expense_claim_id}",  # noqa: E501
    "GET /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/file": "GET /accounting/expenses/{accounting_expense_claim_id}/file",  # noqa: E501
    "GET /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/history": "GET /accounting/expenses/{accounting_expense_claim_id}/events",  # noqa: E501
    "GET /g/{slug}/accounting/expense-payments/{accounting_expense_payment_id}/file": "GET /accounting/expense-payments/{accounting_expense_payment_id}/file",  # noqa: E501
    "GET /g/{slug}/accounting/reports/budget": "GET /accounting/reports/budget",
    "GET /g/{slug}/accounting/reports/budget/export": "GET /accounting/reports/budget/export",
    "GET /g/{slug}/accounting/reports/annual": "GET /accounting/reports/annual",
    "GET /g/{slug}/accounting/reports/annual/export": "GET /accounting/reports/annual/export",
    "GET /g/{slug}/accounting/reports/spheres": "GET /accounting/reports/spheres",
    "GET /g/{slug}/accounting/reports/spheres/export": "GET /accounting/reports/spheres/export",
    "GET /g/{slug}/accounting/setup/budget": "GET /accounting/setup/fiscal-years/{fiscal_year_id}/budget",  # noqa: E501
    "GET /g/{slug}/accounting/setup/ledger-groups": "GET /accounting/setup/ledger-groups",
    "GET /g/{slug}/accounting/audit": "GET /accounting/audits",
    "GET /g/{slug}/accounting/audit/{accounting_audit_id}": "GET /accounting/audits/{accounting_audit_id}",  # noqa: E501
    "GET /g/{slug}/accounting/audit/{accounting_audit_id}/entries": "GET /accounting/audits/{accounting_audit_id}/entries",  # noqa: E501
    "GET /g/{slug}/accounting/audit/{accounting_audit_id}/report": "GET /accounting/audits/{accounting_audit_id}/report",  # noqa: E501
    "GET /g/{slug}/accounting/audit/{accounting_audit_id}/receipts": "GET /accounting/audits/{accounting_audit_id}/receipts",  # noqa: E501
    "GET /g/{slug}/accounting/donations": "GET /accounting/donations",
    "GET /g/{slug}/accounting/donations/{accounting_donation_id}": "GET /accounting/donations/{accounting_donation_id}",  # noqa: E501
    "GET /g/{slug}/accounting/donations/{accounting_donation_id}/history": "GET /accounting/donations/{accounting_donation_id}/events",  # noqa: E501
    "GET /g/{slug}/accounting/donation-receipts": "GET /accounting/donation-receipts",
    "GET /g/{slug}/accounting/donation-receipts/{accounting_donation_receipt_id}": "GET /accounting/donation-receipts/{accounting_donation_receipt_id}",  # noqa: E501
    "GET /g/{slug}/accounting/donation-receipts/{accounting_donation_receipt_id}/file": "GET /accounting/donation-receipts/{accounting_donation_receipt_id}/file",  # noqa: E501
    "GET /g/{slug}/accounting/donation-receipts/print": "GET /accounting/donation-receipts/file",
    "GET /g/{slug}/accounting/donors": "GET /accounting/donors",
    "GET /g/{slug}/accounting/donors/{accounting_donor_id}": "GET /accounting/donors/{accounting_donor_id}",  # noqa: E501
    "GET /g/{slug}/accounting/setup/donations": "GET /accounting/setup/donations",
    "GET /g/{slug}/accounting/setup/donations/signature": "GET /accounting/setup/donations/signature",  # noqa: E501
    "GET /g/{slug}/accounting/setup/donations/sample": "GET /accounting/setup/donations/sample",
    "GET /g/{slug}/accounting/setup/bank-rules": "GET /accounting/setup/bank-rules",
    "GET /g/{slug}/accounting/setup/fiscal-years": "GET /accounting/setup/fiscal-years",
    "GET /g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}": "GET /accounting/setup/fiscal-years/{fiscal_year_id}/opening-balances",  # noqa: E501
    "GET /g/{slug}/register/bank-log": "GET /register/bank-log",
    "GET /g/{slug}/register/changes": "GET /register/changes",
    "GET /g/{slug}/register/fee-charges": "GET /register/fee-charges",
    "GET /g/{slug}/register/fee-kinds": "GET /register/fee-kinds",
    "GET /g/{slug}/register/fee-runs": "GET /register/fee-runs",
    "GET /g/{slug}/register/fee-runs/{fee_run_id}": "GET /register/fee-runs/{fee_run_id}",
    "GET /g/{slug}/register/fee-runs/{fee_run_id}/file": "GET /register/fee-runs/{fee_run_id}/file",
    "GET /g/{slug}/register/fields": "GET /register/fields",
    "GET /g/{slug}/register/honour-catalog": "GET /register/honour-catalog",
    "GET /g/{slug}/register/honours": "GET /register/honours/due",
    "GET /g/{slug}/register/honours/due.csv": "GET /register/honours/due.csv",
    "GET /g/{slug}/register/honours/laudatio.pdf": "GET /register/honours/due",
    "GET /g/{slug}/register/lineup": "GET /register/lineup",
    "GET /g/{slug}/accounting/expense-sheet.pdf": "GET /accounting/expense-sheet.pdf",
    "GET /g/{slug}/register/joining-forms": "GET /register/joining-forms",
    "GET /g/{slug}/register/joining-forms/{books_id}/form.pdf": "GET /register/joining-forms/{books_id}/form.pdf",
    "GET /g/{slug}/register/lists/own/{own_list_id}": "GET /register/own-lists/{own_list_id}/table",
    "GET /g/{slug}/register/lists/own/{own_list_id}.csv": "GET /register/own-lists/{own_list_id}/table",
    "GET /g/{slug}/register/lists/own/{own_list_id}.pdf": "GET /register/own-lists/{own_list_id}/table",
    "GET /g/{slug}/register/lists/own/{own_list_id}/edit": "GET /register/own-lists/{own_list_id}",
    "GET /g/{slug}/register/lists/{list_kind}": "GET /register/lists/{list_kind}",
    "GET /g/{slug}/register/lists/{list_kind}.csv": "GET /register/lists/{list_kind}",
    "GET /g/{slug}/register/lists/{list_kind}.pdf": "GET /register/lists/{list_kind}",
    "GET /g/{slug}/register/me": "GET /register/me",
    "GET /g/{slug}/register/me/people/{person_id}": "GET /register/me/people/{person_id}",
    "GET /g/{slug}/register/me/people/{person_id}/photo": "GET /register/me/people/{person_id}/photo",
    "GET /g/{slug}/register/me/photo": "GET /register/me/photo",
    "GET /g/{slug}/register/people": "GET /register/people",
    "GET /g/{slug}/register/people/{person_id}": "GET /register/people/{person_id}",
    "GET /g/{slug}/register/people/{person_id}/erasure": "GET /register/people/{person_id}/erasure",
    "GET /g/{slug}/register/people/{person_id}/history": "GET /register/people/{person_id}/events",
    "GET /g/{slug}/register/people/{person_id}/honours/{honour_entry_id}/certificate": "GET /register/people/{person_id}/honours/{honour_entry_id}/certificate",
    "GET /g/{slug}/register/people/{person_id}/photo": "GET /register/people/{person_id}/photo",
    "GET /g/{slug}/register/people/{person_id}/qualifications/{qualification_entry_id}/proof": "GET /register/people/{person_id}/qualifications/{qualification_entry_id}/proof",
    "GET /g/{slug}/register/privacy": "GET /register/privacy",
    "GET /g/{slug}/register/privacy/{person_id}/erasure": "GET /register/people/{person_id}/erasure",
    "GET /g/{slug}/register/qualifications": "GET /register/qualifications",
    "GET /g/{slug}/register/values": "GET /register/values",
}

# Web route -> reason (key of ``REASONS``) for the pages without data of their own
EXCEPTIONS: dict[str, str] = {
    "GET /admin/accounts/import": REASONS["FORM"],
    "GET /admin/groups/new": REASONS["FORM"],
    "GET /admin/reset": REASONS["FORM"],
    "GET /groups/new": REASONS["FORM"],
    "GET /g/{slug}/admin/forscore": REASONS["FORM"],
    "GET /g/{slug}/admin/members/{membership_id}/remove": REASONS["FORM"],
    "GET /g/{slug}/admin/stock-import": REASONS["FORM"],
    "GET /g/{slug}/accounting/entries/new": REASONS["FORM"],
    "GET /g/{slug}/accounting/bank/mapping": REASONS["FORM"],
    "GET /g/{slug}/accounting/my-expenses/new": REASONS["FORM"],
    "GET /g/{slug}/accounting/my-expenses/{accounting_expense_claim_id}/edit": REASONS["FORM"],
    "GET /g/{slug}/accounting/donations/new": REASONS["FORM"],
    "GET /g/{slug}/accounting/donations/{accounting_donation_id}/edit": REASONS["FORM"],
    "GET /g/{slug}/accounting/donors/new": REASONS["FORM"],
    "GET /g/{slug}/accounting/donors/{accounting_donor_id}/edit": REASONS["FORM"],
    "GET /g/{slug}/accounting/expenses/new": REASONS["FORM"],
    "GET /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/edit": REASONS["FORM"],
    "GET /g/{slug}/accounting/setup/recurring-entries/new": REASONS["FORM"],
    "GET /g/{slug}/accounting/entries/{accounting_entry_id}/edit": REASONS["FORM"],
    "GET /g/{slug}/inventory/categories/new": REASONS["FORM"],
    "GET /g/{slug}/inventory/categories/{category_id}": REASONS["FORM"],
    "GET /g/{slug}/inventory/import": REASONS["FORM"],
    "GET /g/{slug}/accounting/setup/import": REASONS["FORM"],
    "GET /g/{slug}/register/import": REASONS["FORM"],
    "GET /g/{slug}/inventory/scan": REASONS["FORM"],
    "GET /g/{slug}/inventory/{type_path}/new": REASONS["FORM"],
    "GET /g/{slug}/inventory/{type_path}/{item_id}/edit": REASONS["FORM"],
    "GET /g/{slug}/inventory/{type_path}/{item_id}/maintenance/new": REASONS["FORM"],
    "GET /g/{slug}/inventory/{type_path}/{item_id}/maintenance/{maintenance_id}": REASONS["FORM"],
    "GET /g/{slug}/loans/batch": REASONS["FORM"],
    "GET /g/{slug}/loans/new": REASONS["FORM"],
    "GET /g/{slug}/loans/{loan_id}/extend": REASONS["FORM"],
    "GET /g/{slug}/loans/{loan_id}/return": REASONS["FORM"],
    "GET /g/{slug}/repertoire/new": REASONS["FORM"],
    "GET /g/{slug}/scores/new": REASONS["FORM"],
    "GET /g/{slug}/scores/{score_set_id}/edit": REASONS["FORM"],
    "GET /g/{slug}/setlists/new": REASONS["FORM"],
    "GET /g/{slug}/setlists/{setlist_id}/edit": REASONS["FORM"],
    "GET /g/{slug}/organisation/bring-pledges/{bring_pledge_id}/edit": REASONS["FORM"],
    "GET /g/{slug}/organisation/checklist-items/{checklist_item_id}/edit": REASONS["FORM"],
    "GET /g/{slug}/organisation/checklists/{checklist_id}/edit": REASONS["FORM"],
    "GET /g/{slug}/organisation/contacts/new": REASONS["FORM"],
    "GET /g/{slug}/organisation/contacts/{contact_id}/edit": REASONS["FORM"],
    "GET /g/{slug}/organisation/projects/{project_id}/cash/new": REASONS["FORM"],
    "GET /g/{slug}/organisation/projects/{project_id}/drinks/articles/new": REASONS["FORM"],
    "GET /g/{slug}/organisation/drink-articles/{drink_article_id}/edit": REASONS["FORM"],
    "GET /g/{slug}/organisation/projects/{project_id}/drinks/deliveries/new": REASONS["FORM"],
    "GET /g/{slug}/organisation/drink-deliveries/{drink_delivery_id}/edit": REASONS["FORM"],
    "GET /g/{slug}/organisation/projects/{project_id}/drinks/rest": REASONS["FORM"],
    "GET /g/{slug}/organisation/cash-registers/{cash_register_id}/edit": REASONS["FORM"],
    "GET /g/{slug}/organisation/cash-registers/{cash_register_id}/counts/new": REASONS["FORM"],
    "GET /g/{slug}/organisation/cash-registers/{cash_register_id}/counts/{cash_count_id}/edit": REASONS[
        "FORM"
    ],
    "GET /g/{slug}/organisation/feedback/{feedback_id}/apply": REASONS["FORM"],
    "GET /g/{slug}/organisation/feedback/{feedback_id}/edit": REASONS["FORM"],
    "GET /g/{slug}/organisation/helpers/import": REASONS["FORM"],
    "GET /g/{slug}/organisation/helpers/new": REASONS["FORM"],
    "GET /g/{slug}/organisation/helpers/{helper_id}/edit": REASONS["FORM"],
    "GET /g/{slug}/organisation/milestones/{milestone_id}/edit": REASONS["FORM"],
    "GET /g/{slug}/organisation/notes/{note_id}/edit": REASONS["FORM"],
    "GET /g/{slug}/organisation/packages/{package_id}/edit": REASONS["FORM"],
    "GET /g/{slug}/organisation/print-templates/slips/new": REASONS["FORM"],
    "GET /g/{slug}/organisation/projects/new": REASONS["FORM"],
    "GET /g/{slug}/organisation/projects/{project_id}/checklists/new": REASONS["FORM"],
    "GET /g/{slug}/organisation/projects/{project_id}/copy": REASONS["FORM"],
    "GET /g/{slug}/organisation/projects/{project_id}/edit": REASONS["FORM"],
    "GET /g/{slug}/organisation/projects/{project_id}/milestones/new": REASONS["FORM"],
    "GET /g/{slug}/organisation/projects/{project_id}/notes/new": REASONS["FORM"],
    "GET /g/{slug}/organisation/projects/{project_id}/packages/new": REASONS["FORM"],
    "GET /g/{slug}/organisation/projects/{project_id}/requests/add": REASONS["FORM"],
    "GET /g/{slug}/organisation/projects/{project_id}/reservations/new": REASONS["FORM"],
    "GET /g/{slug}/organisation/projects/{project_id}/setlists/new": REASONS["FORM"],
    "GET /g/{slug}/organisation/projects/{project_id}/shifts/new": REASONS["FORM"],
    "GET /g/{slug}/organisation/projects/{project_id}/tasks/new": REASONS["FORM"],
    "GET /g/{slug}/organisation/projects/{project_id}/template": REASONS["FORM"],
    "GET /g/{slug}/organisation/reservations/{reservation_id}/edit": REASONS["FORM"],
    "GET /g/{slug}/organisation/shifts/{shift_id}/assign": REASONS["FORM"],
    "GET /g/{slug}/organisation/shifts/{shift_id}/edit": REASONS["FORM"],
    "GET /g/{slug}/organisation/tasks/{task_id}/edit": REASONS["FORM"],
    "GET /g/{slug}/organisation/templates/new": REASONS["FORM"],
    "GET /g/{slug}/organisation/templates/{template_id}/checklists/new": REASONS["FORM"],
    "GET /g/{slug}/organisation/templates/{template_id}/edit": REASONS["FORM"],
    "GET /g/{slug}/organisation/templates/{template_id}/milestones/new": REASONS["FORM"],
    "GET /g/{slug}/organisation/templates/{template_id}/packages/new": REASONS["FORM"],
    "GET /g/{slug}/organisation/templates/{template_id}/tasks/new": REASONS["FORM"],
    "GET /g/{slug}/organisation/templates/{template_id}/use": REASONS["FORM"],
    "GET /g/{slug}/admin/imports/{job_id}/targets": REASONS["FRAGMENT"],
    "GET /g/{slug}/inventory/{type_path}/fields": REASONS["FRAGMENT"],
    "GET /g/{slug}/inventory/{type_path}/models": REASONS["FRAGMENT"],
    "GET /g/{slug}/setlists/{setlist_id}/candidates": REASONS["FRAGMENT"],
    "GET /g/{slug}/committee/bylaws/{committee_bylaw_id}/versions/{committee_bylaw_version_id}/form/{form_name}": REASONS[
        "FRAGMENT"
    ],
    "GET /g/{slug}/committee/meetings/{meeting_id}/decisions/proposal": REASONS["FRAGMENT"],
    "GET /g/{slug}/committee/seats/term-end": REASONS["FRAGMENT"],
    "GET /admin": REASONS["NAVIGATION"],
    "GET /admin/back": REASONS["NAVIGATION"],
    "GET /app": REASONS["NAVIGATION"],
    "GET /g/{slug}/admin": REASONS["NAVIGATION"],
    "GET /g/{slug}/instruments": REASONS["NAVIGATION"],
    "GET /g/{slug}/calendar": REASONS["NAVIGATION"],
    "GET /g/{slug}/members": REASONS["NAVIGATION"],
    "GET /g/{slug}/settings": REASONS["NAVIGATION"],
    "GET /app/qr.svg": REASONS["ASSET"],
    "GET /manifest/{key}.webmanifest": REASONS["ASSET"],
    "GET /theme/swatches.css": REASONS["ASSET"],
    "GET /theme/{key}.css": REASONS["ASSET"],
    "GET /g/{slug}/design.css": REASONS["ASSET"],
    "GET /g/{slug}/heading-font": REASONS["ASSET"],
    "GET /g/{slug}/logo": REASONS["ASSET"],
    "GET /g/{slug}/members/{membership_id}/avatar": REASONS["ASSET"],
    "GET /g/{slug}/admin/settings/font-sample": REASONS["ASSET"],
    "GET /g/{slug}/admin/settings/preview": REASONS["ASSET"],
    "GET /s/{token}/design.css": REASONS["ASSET"],
    "GET /s/{token}/heading-font": REASONS["ASSET"],
    "GET /s/{token}/logo": REASONS["ASSET"],
    "GET /auth/callback": REASONS["AUTH"],
    "GET /auth/logged-out": REASONS["AUTH"],
    "GET /auth/login": REASONS["AUTH"],
    "GET /health": REASONS["OPS"],
    "GET /health/live": REASONS["OPS"],
    "GET /health/ready": REASONS["OPS"],
    "GET /mcp": REASONS["OPS"],
    "GET /.well-known/oauth-protected-resource{rest:path}": REASONS["OPS"],
    "GET /mcp/token": REASONS["OPS"],
    "GET /.well-known/oauth-authorization-server{rest:path}": REASONS["OPS"],
    "GET /mcp/.well-known/openid-configuration": REASONS["OPS"],
    "GET /metrics": REASONS["OPS"],
    "GET /calendar/{token}.ics": REASONS["FEED"],
    "GET /s/{token}": REASONS["PUBLIC"],
    "GET /g/{slug}/inventory/labels.pdf": REASONS["PRINT"],
    "GET /g/{slug}/inventory/labels/preview.png": REASONS["PRINT"],
    "GET /g/{slug}/scores/labels.pdf": REASONS["PRINT"],
    "GET /g/{slug}/scores/labels/preview.png": REASONS["PRINT"],
    "GET /g/{slug}/setlists/{setlist_id}/print": REASONS["PRINT"],
    "GET /g/{slug}/organisation/checklists/{checklist_id}/print": REASONS["PRINT"],
    "GET /g/{slug}/organisation/projects/{project_id}/bring-list/print": REASONS["PRINT"],
    "GET /g/{slug}/organisation/projects/{project_id}/bring-slips": REASONS["PRINT"],
    "GET /g/{slug}/organisation/projects/{project_id}/info-sheet/{side}.png": REASONS["PRINT"],
    "GET /g/{slug}/organisation/projects/{project_id}/info-sheets": REASONS["PRINT"],
    "GET /g/{slug}/organisation/projects/{project_id}/shifts/print": REASONS["PRINT"],
    "GET /g/{slug}/organisation/projects/{project_id}/feedback/export.csv": REASONS["PRINT"],
    "GET /g/{slug}/organisation/projects/{project_id}/feedback/export.pdf": REASONS["PRINT"],
    "GET /g/{slug}/register/lists": REASONS["NAVIGATION"],
    "GET /g/{slug}/register/lists/own/new": REASONS["FORM"],
    "GET /g/{slug}/register/lists/labels.pdf": REASONS["PRINT"],
    "GET /g/{slug}/register/people/sheets.pdf": REASONS["PRINT"],
    "GET /g/{slug}/register/people/{person_id}/sheet.pdf": REASONS["PRINT"],
    "GET /g/{slug}/register/people/{person_id}/disclosure.json": REASONS["PRINT"],
    "GET /g/{slug}/register/people/{person_id}/disclosure.pdf": REASONS["PRINT"],
    "GET /register/link/{token}": REASONS["FORM"],
}

# Follow-up issue per area of KNOWN_GAPS (below), all of the milestone "API-Parität".
GAP_ISSUES: dict[str, int] = {}

# Web pages that show data the API does not give yet, grouped by area. The issue of the area closes
# them and removes them from here. This table only shrinks: a new page gets its API route in its
# own pull request (rule "Pflicht im selben PR" of the repository).
KNOWN_GAPS: dict[str, list[str]] = {}

# Only ever lower this number, in the pull request that closes a gap (the test demands the exact
# value). A new page needs its API route, so the gaps may not grow.
MAX_KNOWN_GAPS = 0


def web_get_routes() -> set[str]:
    """Collects every route of the web UI that reads.

    :return: Keys like ``"GET /g/{slug}/scores"``; routes of the API are skipped.
    """
    keys: set[str] = set()
    for router in ALL_ROUTERS:
        for route in iter_routes(router):
            if "GET" in (route.methods or ()) and not route.path.startswith(API_PREFIX):
                keys.add(f"GET {route.path}")
    return keys


def gap_routes() -> list[str]:
    """Lists the routes of ``KNOWN_GAPS``.

    :return: Every web route listed in ``KNOWN_GAPS``.
    """
    return [route for routes in KNOWN_GAPS.values() for route in routes]


def test_every_web_page_has_an_api_route_an_exception_or_a_known_gap() -> None:
    """A new page fails the test until it is sorted into one of the three tables."""
    listed = set(COVERED) | set(EXCEPTIONS) | set(gap_routes())
    new = sorted(web_get_routes() - listed)

    assert not new, (
        f"{len(new)} Web-Seite(n) ohne API-Route: {new}. Eine Seite, die Daten zeigt, bekommt im "
        "selben PR einen API-GET mit denselben Daten (/api/v1). Dann die Seite mit der API-Route "
        "in COVERED eintragen. Nur eine Seite ohne eigene Daten (Formular, Fragment, Navigation, "
        "Datei des Designs, Druckansicht) kommt mit Grund in EXCEPTIONS. KNOWN_GAPS ist für neue "
        "Seiten tabu (docs/architektur/web-api-und-dateien.md)."
    )


def test_no_entry_points_to_a_web_page_that_is_gone() -> None:
    """An entry for a web page that is gone is stale and has to leave the tables."""
    stale = sorted((set(COVERED) | set(EXCEPTIONS) | set(gap_routes())) - web_get_routes())

    assert not stale, (
        f"Einträge für Web-Seiten, die es nicht mehr gibt: {stale}. Aus COVERED, EXCEPTIONS oder "
        "KNOWN_GAPS entfernen bzw. auf den neuen Pfad ändern."
    )


def test_a_web_page_is_listed_in_one_table_only() -> None:
    """A web page stands in exactly one table, and once in ``KNOWN_GAPS``."""
    gaps = gap_routes()
    twice = sorted({route for route in gaps if gaps.count(route) > 1})
    both = sorted(
        (set(COVERED) & set(EXCEPTIONS))
        | (set(COVERED) & set(gaps))
        | (set(EXCEPTIONS) & set(gaps))
    )

    assert not twice + both, (
        f"Mehrfach eingetragen: {twice + both}. Eine Web-Seite steht in genau einer Tabelle; ist "
        "die Lücke geschlossen, wird sie aus KNOWN_GAPS gestrichen."
    )


@OPENAPI_PATHS
def test_every_covering_api_route_exists(app: FastAPI) -> None:
    """Every API route named in ``COVERED`` exists in the app."""
    existing = api_routes(app)
    missing = sorted({f"{web} -> {api}" for web, api in COVERED.items() if api not in existing})

    assert not missing, f"COVERED nennt API-Routen, die es nicht gibt: {missing}"


def test_every_exception_has_a_reason() -> None:
    """An exception without a real reason is a gap in disguise."""
    assert all(len(reason) > 20 for reason in EXCEPTIONS.values())
    assert all(reason in REASONS.values() for reason in EXCEPTIONS.values())


def test_every_gap_area_has_a_follow_up_issue() -> None:
    """Each area of ``KNOWN_GAPS`` names the issue that closes it."""
    assert set(KNOWN_GAPS) == set(GAP_ISSUES)


def test_known_gaps_only_shrink() -> None:
    """The number of gaps equals ``MAX_KNOWN_GAPS``, which only goes down with a closed gap."""
    assert len(gap_routes()) == MAX_KNOWN_GAPS, (
        f"{len(gap_routes())} Lücken, MAX_KNOWN_GAPS ist {MAX_KNOWN_GAPS}. Schließt eine Lücke, "
        "wird die Zahl gesenkt. Neue Seiten brauchen einen API-GET, KNOWN_GAPS wächst nicht."
    )
