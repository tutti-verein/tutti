# SPDX-License-Identifier: AGPL-3.0-or-later
"""Personal calendar subscription (iCal, #604).

Every member may make a secret link in their profile (#1364) and subscribe to it in Apple Calendar,
Google Calendar or Outlook. The link is the one exception to "login only through OIDC" (decision
of 08.12.2026, it reverses the one of #452): it only reads, holds little and can be revoked at any
time. Modules announce what they put into the feed through ``ModuleSpec.calendar_kinds`` and
``ModuleSpec.calendar_entries`` (``kinds``); the core keeps the link (``service``), writes the
iCal text itself (``ical``, no extra dependency) and serves the page, the feed and the API
(``routes``, ``api``). ``CALENDAR_FEEDS_ENABLED=false`` switches all of it off per instance.
"""
