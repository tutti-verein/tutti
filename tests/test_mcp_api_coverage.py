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
"""

from typing import Any

import pytest
from fastapi import FastAPI
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.test_mcp_server import idp, mcp_client, rpc, token  # noqa: F401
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
    "GET /accounts/{account_id}/exports": "list_account_exports",
    "POST /accounts/{account_id}/exports": "start_account_export",
    "GET /accounts/{account_id}/stats": "get_account_stats",
    "DELETE /me/avatar": "delete_my_avatar",
    "DELETE /me/calendar": "delete_my_calendar",
    "GET /me/calendar": "get_my_calendar",
    "PUT /me/calendar/kinds": "set_calendar_kinds",
    "GET /members": "list_members",
    "GET /mine/tasks": "list_my_tasks",
    "DELETE /modules/order": "reset_module_order",
    "PUT /modules/order": "set_module_order",
    "GET /overview": "get_overview",
    "DELETE /overview/preferences": "reset_overview_preferences",
    "PUT /overview/preferences": "set_overview_preferences",
    "GET /permissions": "list_permissions",
    "GET /roles": "list_roles",
    "GET /roles/log": "list_role_log",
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
    "POST /committee/meetings/{meeting_id}/order": "order_meeting",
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
    "GET /register/values": "list_register_values",
    "POST /register/values": "create_register_value",
    "PUT /register/values/order": "reorder_register_values",
    "PATCH /register/values/{value_id}": "update_register_value",
    "DELETE /register/values/{value_id}": "delete_register_value",
    "GET /register/people": "search_register_people",
    "POST /register/people": "create_register_person",
    "GET /register/people/{person_id}": "get_register_person",
    "PATCH /register/people/{person_id}": "update_register_person",
    "DELETE /register/people/{person_id}": "delete_register_person",
    "POST /register/people/{person_id}/access-link": "create_register_access_link",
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
    "GET /register/people/{person_id}/honours": "list_register_person_honours",
    "POST /register/people/{person_id}/honours": "add_register_person_honour",
    "PATCH /register/people/{person_id}/honours/{honour_entry_id}": "update_register_person_honour",  # noqa: E501
    "DELETE /register/people/{person_id}/honours/{honour_entry_id}": "delete_register_person_honour",  # noqa: E501
    "DELETE /register/people/{person_id}/honours/{honour_entry_id}/certificate": "delete_register_certificate",  # noqa: E501
    "GET /register/honours/due": "list_due_register_honours",
    "GET /register/upcoming": "get_register_upcoming",
    "GET /register/privacy": "get_register_privacy",
    "PUT /register/privacy": "set_register_privacy",
    "POST /register/privacy/{person_id}/erase": "erase_register_person",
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
    "GET /register/people/{person_id}/fees": "list_register_person_fees",
    "POST /register/people/{person_id}/fees": "add_register_person_fee",
    "PATCH /register/people/{person_id}/fees/{fee_id}": "update_register_person_fee",
    "DELETE /register/people/{person_id}/fees/{fee_id}": "delete_register_person_fee",
    "GET /register/people/{person_id}/bank": "get_register_person_bank",
    "PATCH /register/people/{person_id}/bank": "update_register_person_bank",
    "DELETE /register/people/{person_id}/bank": "delete_register_person_bank",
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
    "POST /committee/rubrics/order": "order_committee_rubrics",
    "DELETE /committee/rubrics/{rubric_id}": "delete_committee_rubric",
    "GET /committee/rubrics/{rubric_id}": "get_committee_rubric",
    "PATCH /committee/rubrics/{rubric_id}": "update_committee_rubric",
    "POST /committee/seats": "create_committee_seat",
    "POST /committee/seats/order": "order_committee_seats",
    "POST /committee/offices/order": "order_committee_offices",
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
    "GET /register/me/photo": BINARY,
    "POST /register/me/photo": UPLOAD,
    "GET /register/me/people/{person_id}/photo": BINARY,
    "POST /register/me/people/{person_id}/photo": UPLOAD,
    # Certificates and the order list of the honours (#717): files and a download
    "GET /register/people/{person_id}/honours/{honour_entry_id}/certificate": BINARY,
    "POST /register/people/{person_id}/honours/{honour_entry_id}/certificate": UPLOAD,
    "GET /register/honours/due.csv": BINARY,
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
    "POST /committee/bylaws/{bylaw_id}/versions/{version_id}/status": ASSISTANT_LOCK,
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
    "GET /scores/{score_set_id}/files/{file_id}": BINARY,
    "GET /setlists/{setlist_id}/gema.csv": BINARY,
    "GET /setlists/{setlist_id}/toc": BINARY,
    # File upload (multipart): a tool cannot carry the file
    "POST /committee/meetings/import": UPLOAD,
    "GET /members/candidates": MEMBERSHIP_LOCK,
    "POST /members": MEMBERSHIP_LOCK,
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
    "POST /organisation/feedback/{feedback_id}/photo": UPLOAD,
    "POST /organisation/projects/{project_id}/documents": UPLOAD,
    "POST /scores/{score_set_id}/files": UPLOAD,
    "PUT /scores/{score_set_id}/receipt": UPLOAD,
    "POST /stock-import": UPLOAD,
    # Only for the apps or the login: sync cursors, forScore, demo login, server data, links
    "GET /changes": APP_ONLY,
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
    "GET /inventory/changes": APP_ONLY,
    "GET /links/{code}": APP_ONLY,
    "GET /links/{code}/qr": APP_ONLY,
    "GET /me/avatar": APP_ONLY,
    "PUT /me/onboarding": APP_ONLY,
    "GET /organisation/changes": APP_ONLY,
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
        tools = rpc(test_client, token(idp), "tools/list", {})["tools"]
    names = {tool["name"] for tool in tools}
    missing = sorted({tool for tool in COVERED.values() if tool not in names})

    assert not missing, f"COVERED nennt Tools, die der MCP-Server nicht anbietet: {missing}"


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
